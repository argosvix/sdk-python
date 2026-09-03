"""LiteLLM integration: record every LiteLLM completion in Argosvix.

Usage (LiteLLM SDK)::

    import litellm
    from argosvix.litellm_callback import ArgosvixLogger

    litellm.callbacks = [ArgosvixLogger()]  # reads ARGOSVIX_API_KEY

Usage (LiteLLM proxy) — put this in a ``custom_callbacks.py`` next to your
``config.yaml`` and reference it as ``litellm_settings.callbacks:
custom_callbacks.argosvix_logger``::

    from argosvix.litellm_callback import ArgosvixLogger
    argosvix_logger = ArgosvixLogger()

Design notes:
  - ``litellm`` is an optional dependency: this module is the only place that
    imports it, so ``import argosvix`` works without LiteLLM installed.
  - Cost precedence: LiteLLM's own ``response_cost`` (it prices 100+ providers,
    including ones Argosvix has no table for) with a fallback to the Argosvix
    pricing table when LiteLLM reports nothing.
  - Providers are mapped to the Argosvix ingest vocabulary (openai / anthropic /
    gemini / mistral / xai / moonshot / deepseek). Azure OpenAI still arrives as
    "openai". Calls to unmapped providers are skipped with a one-time warning per
    provider — never silently dropped.
  - Streaming: LiteLLM fires the success callback once per call with the
    assembled response, so no stream proxying is needed here.
  - Recording is best-effort: a recording failure never breaks the LLM call.
"""

from __future__ import annotations

import sys
import threading
from typing import Any

try:
    from litellm.integrations.custom_logger import CustomLogger
except ImportError as _exc:  # pragma: no cover - exercised only without litellm
    raise ImportError(
        "argosvix.litellm_callback requires the litellm package. "
        "Install it with: pip install litellm  (or: pip install 'argosvix[litellm]')"
    ) from _exc

from argosvix.client import _best_effort, _build_tags, _resolve_trace_fields
from argosvix.pricing import calculate_cost_with_cache
from argosvix.recorder import Recorder, generate_id, now_iso
from argosvix.types import ArgosvixConfig, LlmCallRecord, Provider

# LiteLLM's custom_llm_provider → Argosvix ingest provider.
# 2026-07-17: xAI / Moonshot は実プロバイダーで記録する(founder 確定。
# 従来は "openai" 寄せだった)。Azure OpenAI は従来どおり "openai"。
_PROVIDER_MAP: dict[str, Provider] = {
    "openai": "openai",
    "azure": "openai",
    "azure_ai": "openai",
    "xai": "xai",
    "moonshot": "moonshot",
    # 2026-07-26: DeepSeek が抜けていた。LiteLLM の識別子は "deepseek"
    # (docs.litellm.ai/docs/providers/deepseek で確認)。
    "deepseek": "deepseek",
    # 2026-08-05: Qwen(Alibaba)。LiteLLM の識別子は "dashscope"
    # (docs.litellm.ai/docs/providers/dashscope で確認)。"qwen" 名義も受ける
    "dashscope": "alibaba",
    "qwen": "alibaba",
    # 2026-09-03: Meta Model API(Muse Spark)。LiteLLM の識別子は "meta"
    # (docs.litellm.ai/docs/providers/meta で確認。"meta/muse-spark-1.3" の形で届く)
    "meta": "meta",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "vertex_ai": "gemini",
    "google": "gemini",
    "mistral": "mistral",
}

_warned_providers: set[str] = set()
_warn_lock = threading.Lock()


def _warn_unmapped_provider_once(provider: str) -> None:
    with _warn_lock:
        if provider in _warned_providers:
            return
        _warned_providers.add(provider)
    print(
        f"[argosvix] litellm provider '{provider}' is not supported by the "
        "Argosvix ingest API (openai / anthropic / gemini / mistral / xai / "
        "moonshot / deepseek / alibaba / meta); calls to "
        "it are not recorded.",
        file=sys.stderr,
    )


def _get(obj: Any, key: str) -> Any:
    """Read a key from either a dict or an attribute-style object."""
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _latency_ms(start_time: Any, end_time: Any) -> int:
    try:
        return max(0, int((end_time - start_time).total_seconds() * 1000))
    except (TypeError, AttributeError):
        return 0


class ArgosvixLogger(CustomLogger):
    """A LiteLLM ``CustomLogger`` that records calls to Argosvix.

    Handles sync + async and success + failure events. ``flush()`` sends any
    buffered records immediately — call it before exit in short-lived
    environments (serverless, scripts).
    """

    def __init__(self, config: ArgosvixConfig | None = None) -> None:
        super().__init__()
        self._cfg = config or ArgosvixConfig()
        self._recorder = Recorder(self._cfg)

    # -- lifecycle ---------------------------------------------------------

    def flush(self) -> None:
        """Send buffered records now (blocking)."""
        self._recorder.flush_blocking()

    def close(self) -> None:
        """Flush and stop the background timer."""
        self._recorder.close()

    # -- LiteLLM hooks -----------------------------------------------------

    def log_success_event(
        self, kwargs: Any, response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._record_success(kwargs, response_obj, start_time, end_time)

    async def async_log_success_event(
        self, kwargs: Any, response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._record_success(kwargs, response_obj, start_time, end_time)

    def log_failure_event(
        self, kwargs: Any, response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._record_failure(kwargs, start_time, end_time)

    async def async_log_failure_event(
        self, kwargs: Any, response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        self._record_failure(kwargs, start_time, end_time)

    # -- record building ---------------------------------------------------

    def _resolve_provider_model(self, kwargs: Any) -> tuple[Provider | None, str]:
        litellm_params = _get(kwargs, "litellm_params") or {}
        raw_provider = str(_get(litellm_params, "custom_llm_provider") or "")
        raw_model = str(_get(kwargs, "model") or "unknown")
        # LiteLLM models may carry a provider prefix ("xai/grok-4.5").
        if not raw_provider and "/" in raw_model:
            raw_provider = raw_model.split("/", 1)[0]
        model = raw_model.split("/", 1)[1] if "/" in raw_model else raw_model
        provider = _PROVIDER_MAP.get(raw_provider)
        if provider is None:
            _warn_unmapped_provider_once(raw_provider or "unknown")
            return None, model
        return provider, model

    @_best_effort
    def _record_success(
        self, kwargs: Any, response_obj: Any, start_time: Any, end_time: Any
    ) -> None:
        provider, fallback_model = self._resolve_provider_model(kwargs)
        if provider is None:
            return
        # For streaming calls the assembled response arrives either directly or
        # under complete_streaming_response, depending on the LiteLLM version.
        response = response_obj or _get(kwargs, "complete_streaming_response")
        model = str(_get(response, "model") or fallback_model)
        usage = _get(response, "usage")
        prompt_tokens = _to_int(_get(usage, "prompt_tokens"))
        completion_tokens = _to_int(_get(usage, "completion_tokens"))
        total_tokens = _to_int(_get(usage, "total_tokens")) or (prompt_tokens + completion_tokens)
        details = _get(usage, "prompt_tokens_details")
        # Moonshot Kimi 形は usage トップレベルの cached_tokens(2026-07-17 公式 docs 照合)
        cached_read = _to_int(_get(details, "cached_tokens")) or _to_int(
            _get(usage, "cached_tokens")
        )

        # Cost: LiteLLM's own calculation first (broadest provider coverage).
        # A LiteLLM cache hit legitimately costs $0.00 (cache_hit=True,
        # response_cost=0.0) — falling back to the pricing table there would
        # bill a call that had no provider spend (Codex review major 1).
        litellm_cost = _get(kwargs, "response_cost")
        cache_savings = 0.0
        if _get(kwargs, "cache_hit") is True:
            cost = float(litellm_cost) if isinstance(litellm_cost, (int, float)) else 0.0
        elif isinstance(litellm_cost, (int, float)) and litellm_cost > 0:
            cost = float(litellm_cost)
        else:
            cost, cache_savings = calculate_cost_with_cache(
                provider, model, prompt_tokens, completion_tokens, cached_read, 0
            )

        record = LlmCallRecord(
            id=generate_id(),
            provider=provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=cost,
            latency_ms=_latency_ms(start_time, end_time),
            timestamp=now_iso(),
            tags=self._tags(provider),
            **_resolve_trace_fields(self._cfg),
            cached_read_tokens=cached_read or None,
            cache_savings_usd=cache_savings or None,
        )
        self._recorder.record(record)

    @_best_effort
    def _record_failure(self, kwargs: Any, start_time: Any, end_time: Any) -> None:
        provider, model = self._resolve_provider_model(kwargs)
        if provider is None:
            return
        exception = _get(kwargs, "exception")
        # A stream can fail mid-flight after emitting billable tokens. LiteLLM
        # preserves the partial usage (complete_streaming_response / usage on
        # kwargs) and a response_cost — record them instead of zero-counting a
        # call the provider still bills (Codex review major 2).
        partial = _get(kwargs, "complete_streaming_response")
        usage = _get(partial, "usage") or _get(kwargs, "usage")
        prompt_tokens = _to_int(_get(usage, "prompt_tokens"))
        completion_tokens = _to_int(_get(usage, "completion_tokens"))
        total_tokens = _to_int(_get(usage, "total_tokens")) or (prompt_tokens + completion_tokens)
        litellm_cost = _get(kwargs, "response_cost")
        if isinstance(litellm_cost, (int, float)) and litellm_cost > 0:
            cost = float(litellm_cost)
        elif total_tokens > 0:
            cost, _ = calculate_cost_with_cache(
                provider, model, prompt_tokens, completion_tokens, 0, 0
            )
        else:
            cost = 0.0
        record = LlmCallRecord(
            id=generate_id(),
            provider=provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=cost,
            latency_ms=_latency_ms(start_time, end_time),
            timestamp=now_iso(),
            tags=self._tags(provider),
            **_resolve_trace_fields(self._cfg),
            error=str(exception) if exception is not None else "unknown error",
        )
        self._recorder.record(record)

    def _tags(self, provider: Provider) -> dict[str, str]:
        tags = _build_tags(self._cfg, provider, None)
        tags.setdefault("integration", "litellm")
        return tags
