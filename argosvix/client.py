"""wrap(): transparent monkeypatching of LLM provider clients.

Supported providers: OpenAI, Anthropic, Gemini, and Mistral as native clients, plus the
OpenAI-compatible endpoints of xAI (Grok), Moonshot (Kimi), DeepSeek, Alibaba (Qwen) and
Meta (Muse Spark) through the OpenAI client.

Design principles:
- Provider detection compares the constructor class name in lowercase; an OpenAI client is
  further told apart by its base_url host (or an explicit provider= override).
- Wrapping an already-wrapped client is a no-op (idempotent).
- The original method is saved and replaced with a new one (monkeypatch pattern).
- On the error path, the call is recorded in try/except while the exception is
  propagated to the user (no silent failures).
"""

from __future__ import annotations

import functools
import inspect
import json
import logging
import threading
import time
from urllib.parse import urlparse
from types import SimpleNamespace
from typing import Any, Callable, TypeVar

from argosvix._version import get_version
from argosvix.context import get_ambient_prompt_tag, get_ambient_trace_context, pin_context
from argosvix.pricing import calculate_cost, calculate_cost_with_cache
from argosvix.recorder import Recorder, generate_id, now_iso
from argosvix.redaction import (
    has_any_redaction,
    merge_redaction_counts,
    redact_pii,
    redact_pii_with_counts,
)
from argosvix.types import ArgosvixConfig, ErrorDetails, LlmCallRecord, Provider, RequestMeta

logger = logging.getLogger("argosvix")

_F = TypeVar("_F", bound=Callable[..., None])


def _best_effort(fn: _F) -> _F:
    """Keep synchronous exceptions in recording helpers from leaking into the host app
    (observation is best-effort).

    _record_success_* / _record_error run token extraction, tag construction, cost
    calculation, and redaction on the host thread before calling recorder.record().
    If they threw here, the provider call would have succeeded yet the host would
    never get its response (violating the public promise). On the error path,
    swallowing the throw lets the bare `raise` right after the call re-send the
    original provider exception unchanged (a recording failure never morphs the
    provider exception). BaseException (KeyboardInterrupt/SystemExit) is not caught.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        try:
            fn(*args, **kwargs)
        except Exception:  # noqa: BLE001 - observability must not break host app
            logger.debug("argosvix %s failed", getattr(fn, "__name__", "record"), exc_info=True)

    return wrapper  # type: ignore[return-value]


# The Recorder reference is carried as an attribute on the client object itself so
# its lifetime is strictly bound to the client. This structurally defends against
# id() reuse (the pattern where the same address is assigned to a new object after
# GC) accidentally associating a Recorder with a different client.
_recorder_attr = "__argosvix_recorder__"
_wrap_marker_attr = "__argosvix_wrapped__"


_warned_stream_providers: set[str] = set()


def _warn_stream_unsupported_once(provider: str) -> None:
    """Warn only once for stream=True calls, so heavy streaming does not pollute logs."""
    if provider in _warned_stream_providers:
        return
    _warned_stream_providers.add(provider)
    logger.warning(
        "argosvix wrap(%s): stream=True calls are not yet observable "
        "(usage tokens arrive only at stream completion). Calls pass through unwrapped — "
        "no record will be sent. Stream-aware wrap is planned for a future release.",
        provider,
    )


def _warn_unwrapped_stream_helper_once(provider: str, helper: str) -> None:
    """Warn once when a streaming helper that is not recorded (a separate method) is detected.

    create(stream=True) / generate_content[_stream] are recorded, but some SDKs have
    separately named streaming helpers (Anthropic messages.stream() / Mistral
    chat.stream) that are currently not recorded. Be explicit so budget/policy gate
    users do not silently pass through.
    """
    key = f"{provider}:{helper}"
    if key in _warned_stream_providers:
        return
    _warned_stream_providers.add(key)
    logger.warning(
        "argosvix wrap(%s): %s() streaming helper is not yet recorded by argosvix "
        "(use the streaming path that argosvix wraps, or expect these calls to be unobserved). "
        "Coverage is planned in a follow-up.",
        provider,
        helper,
    )


def _is_async_callable(fn: Any) -> bool:
    """iscoroutinefunction + functools.wraps 装飾を剥がした再判定。

    openai 3.x / anthropic 1.x(実測では 0.125 以降)の async メソッドは wraps 装飾の
    同期関数越しに公開されるため、素の iscoroutinefunction が False を返し、async
    クライアントに同期ラッパーが当たって記録が壊れていた(2026-08-28 #89 で実測)。
    __wrapped__ 連鎖を剥がして再判定する。
    """
    if inspect.iscoroutinefunction(fn):
        return True
    try:
        return inspect.iscoroutinefunction(inspect.unwrap(fn))
    except Exception:
        return False


def wrap(client: Any, config: ArgosvixConfig | None = None) -> Any:
    """Wrap an LLM provider SDK client to transparently record every call.

    Idempotent: wrapping the same client twice is a no-op.

    Example:
        from openai import OpenAI
        from argosvix import wrap, ArgosvixConfig

        client = wrap(
            OpenAI(),
            ArgosvixConfig(api_key="argosvix_live_..."),
        )
        resp = client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "Hello"}],
        )
    """
    cfg = config or ArgosvixConfig()
    if getattr(client, _wrap_marker_attr, False):
        return client

    provider = _detect_provider(client, cfg.provider)
    if provider is None:
        logger.debug("argosvix wrap(): could not detect provider, returning client unchanged")
        return client

    recorder = Recorder(cfg)
    # Register as the destination for observations emitted by with_span (imported
    # inside the function to avoid a circular import). When multiple clients are
    # wrapped, the last recorder becomes the sink.
    from argosvix.context import _register_observation_sink

    _register_observation_sink(recorder)

    # Each _wrap_xxx returns True when the monkeypatch succeeds. On failure (the
    # expected method is missing) it returns False and the main wrap() does not set
    # the marker (preserving idempotency: a subsequent wrap call can retry from
    # detection). An earlier design set marker=True even on the failure path, causing
    # a regression where re-wrapping was silently skipped by the no-op return.
    if provider in ("openai", "xai", "moonshot", "deepseek", "alibaba", "meta"):
        # xai / moonshot / deepseek は OpenAI 互換 API 経由なので wrapper 実装は openai を共有し、
        # 記録上の provider だけ実プロバイダーにする(明示指定 config.provider="xai" 等
        # でも wrap が成立するように。Codex 2026-07-17 blocker 1)。
        # chat.completions.create and responses.create are wrapped independently;
        # wrapped=True if either succeeds (so a responses-only client is still observed).
        wrapped_chat = _wrap_openai(client, recorder, cfg)
        wrapped_responses = _wrap_openai_responses(client, recorder, cfg)
        wrapped = wrapped_chat or wrapped_responses
    elif provider == "anthropic":
        wrapped = _wrap_anthropic(client, recorder, cfg)
    elif provider == "gemini":
        wrapped = _wrap_gemini(client, recorder, cfg)
    elif provider == "mistral":
        wrapped = _wrap_mistral(client, recorder, cfg)
    else:
        logger.warning(
            "argosvix wrap(): %s provider detected but not yet implemented in Python SDK.",
            provider,
        )
        recorder.close()
        return client

    if not wrapped:
        recorder.close()
        return client

    try:
        setattr(client, _wrap_marker_attr, True)
        setattr(client, _recorder_attr, recorder)
    except (AttributeError, TypeError):
        # Some clients use __slots__ and cannot take new attributes. Wrapping still
        # succeeds, but get_recorder() returns None (__slots__ clients are rare).
        pass
    return client


def get_recorder(client: Any) -> Recorder | None:
    """Get the Recorder instance associated with a wrapped client (e.g. for flushing)."""
    return getattr(client, _recorder_attr, None)


def _detect_provider(client: Any, override: Provider | None) -> Provider | None:
    if override is not None:
        return override
    ctor_name = type(client).__name__.lower()
    if "openai" in ctor_name:
        return "openai"
    if "anthropic" in ctor_name:
        return "anthropic"
    if "mistral" in ctor_name:
        return "mistral"
    # google-genai = Client / google-generativeai = GenerativeModel
    if "genai" in ctor_name or "google" in ctor_name or "generativemodel" in ctor_name:
        return "gemini"
    # Shape fallback (adapter / proxy clients with unrecognized constructor names).
    if hasattr(client, "messages") and hasattr(client.messages, "create"):
        return "anthropic"
    if hasattr(client, "chat") and hasattr(client.chat, "complete"):
        return "mistral"
    if hasattr(client, "chat") and hasattr(getattr(client.chat, "completions", None), "create"):
        return "openai"
    # Responses-only OpenAI-compatible adapters/proxies. Without this branch,
    # detection returns None and the whole wrap becomes a no-op — bypassing not just
    # recording but also the budget/policy gates.
    if hasattr(client, "responses") and hasattr(getattr(client, "responses", None), "create"):
        return "openai"
    return None


def _resolve_openai_compat_provider(client: Any) -> Provider:
    """OpenAI 互換クライアントの実プロバイダーを宛先 URL(base_url)から判別する。

    xAI / Moonshot は OpenAI 互換 API 経由で使われるため従来は "openai" として
    記録していたが、2026-07-17 から実プロバイダーで記録する(founder 確定)。
    base_url が読めない・未知ホストは従来どおり "openai"(Azure OpenAI 含む)。
    ArgosvixConfig(provider=...) の明示指定は _detect_provider 側で常に優先。
    """
    base = getattr(client, "base_url", None)
    host = ""
    try:
        host = urlparse(str(base)).hostname or "" if base else ""
    except Exception:
        return "openai"
    host = host.lower()
    if host == "api.x.ai" or host.endswith(".x.ai"):
        return "xai"
    if (
        host in ("api.moonshot.ai", "api.moonshot.cn", "api.kimi.ai", "api.kimi.com")
        or host.endswith(".moonshot.ai")
        or host.endswith(".moonshot.cn")
        or host.endswith(".kimi.ai")
        or host.endswith(".kimi.com")
    ):
        return "moonshot"
    # api.deepseek.com(api-docs.deepseek.com 掲載の公式 API ホスト。2026-07-21 追加)
    if host == "api.deepseek.com" or host.endswith(".deepseek.com"):
        return "deepseek"
    # DashScope(Alibaba Model Studio)の OpenAI 互換ホスト(2026-08-05 追加)
    # *.aliyuncs.com 全域は Alibaba Cloud 全サービスを含むため広すぎる。
    # 公式 Base URL 一覧(alibabacloud.com/help/en/model-studio/base-url、
    # 2026-08-05 実照合)に載る形だけを許可: dashscope[-intl|-us] /
    # <region>.dashscope / {ws}.{region}.maas / trial.{region}.maas
    if (
        host == "dashscope.aliyuncs.com"
        or host == "dashscope-intl.aliyuncs.com"
        or host == "dashscope-us.aliyuncs.com"
        or host.endswith(".dashscope.aliyuncs.com")
        or (host.startswith("dashscope") and host.endswith(".aliyuncs.com"))
        or host.endswith(".maas.aliyuncs.com")
        or host == "api.qwencloud.com"
        or host.endswith(".qwencloud.com")
    ):
        return "alibaba"
    # Meta Model API(dev.meta.ai/docs 掲載の公式 Base URL = https://api.meta.ai/v1、
    # 2026-09-03 追加)。meta.ai は消費者向け Meta AI と同じドメインなので
    # *.meta.ai 全域は取らず、公式に載る api.meta.ai だけを許可する
    if host == "api.meta.ai":
        return "meta"
    return "openai"


# ----------------------------------------------------------------------
# OpenAI wrap
# ----------------------------------------------------------------------


def _wrap_openai(client: Any, recorder: Recorder, cfg: ArgosvixConfig) -> bool:
    completions = getattr(getattr(client, "chat", None), "completions", None)
    if completions is None or not hasattr(completions, "create"):
        logger.debug("argosvix wrap(openai): chat.completions.create not found, skipping")
        return False

    original_create = completions.create
    # OpenAI 互換の実プロバイダー(xai / moonshot / openai)。明示指定は detect 側で優先済み
    compat = cfg.provider or _resolve_openai_compat_provider(client)

    if _is_async_callable(original_create):
        # AsyncOpenAI: chat.completions.create is a coroutine. Record via an async
        # wrapper that joins the await chain.
        async def wrapped_create_async(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            request_meta = _build_request_meta(kwargs)
            if kwargs.get("stream"):
                fallback_model = str(kwargs.get("model", "unknown"))
                # Without include_usage, no usage arrives on the stream and the call
                # would be recorded as 0 tokens / $0. Inject it only when unset
                # (an explicit setting is respected).
                _so = kwargs.get("stream_options") or {}
                usage_injected = _so.get("include_usage") is None
                if usage_injected:
                    kwargs = {**kwargs, "stream_options": {**_so, "include_usage": True}}
                await _gate_check_for_stream_async(
                    recorder,
                    cfg,
                    provider=compat,
                    model=fallback_model,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                try:
                    stream = await original_create(*args, **kwargs)
                except Exception as exc:
                    _record_error(
                        recorder,
                        cfg,
                        provider=compat,
                        model=fallback_model,
                        latency_ms=_ms(started),
                        exc=exc,
                        request_meta=request_meta,
                        payload=kwargs,
                    )
                    raise
                accumulate, finalize, on_error = _openai_stream_handlers(
                    recorder, cfg, request_meta, kwargs, fallback_model, started=started, provider=compat
                )
                return _AsyncRecordingStream(
                    stream,
                    accumulate=accumulate,
                    finalize=finalize,
                    on_error=on_error,
                    started=started,
                    skip_yield=_openai_usage_only_chunk if usage_injected else None,
                )
            try:
                await recorder.budget_gate.check_async(payload=kwargs)
                response = await original_create(*args, **kwargs)
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                _record_error(
                    recorder,
                    cfg,
                    provider=compat,
                    model=str(kwargs.get("model", "unknown")),
                    latency_ms=latency_ms,
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_success_openai(
                recorder,
                cfg,
                response,
                provider=compat,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=kwargs,
                capture=_capture_chat_content(cfg, kwargs, response),
            )
            return response

        completions.create = wrapped_create_async  # type: ignore[method-assign]
        return True

    def wrapped_create(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        request_meta = _build_request_meta(kwargs)
        # Stream mode: wrap the returned iterator in a transparent proxy and record
        # with the usage from the final chunk once the stream completes. To get
        # tokens, the caller must pass stream_options={"include_usage": True}
        # (OpenAI's specification).
        if kwargs.get("stream"):
            fallback_model = str(kwargs.get("model", "unknown"))
            # Without include_usage, OpenAI returns no usage on the stream and the
            # call would be recorded as 0 tokens / $0. Inject it only when unset
            # (an explicit setting is respected).
            _so = kwargs.get("stream_options") or {}
            usage_injected = _so.get("include_usage") is None
            if usage_injected:
                kwargs = {**kwargs, "stream_options": {**_so, "include_usage": True}}
            _gate_check_for_stream(
                recorder,
                cfg,
                provider=compat,
                model=fallback_model,
                request_meta=request_meta,
                payload=kwargs,
            )
            try:
                stream = original_create(*args, **kwargs)
            except Exception as exc:
                _record_error(
                    recorder,
                    cfg,
                    provider=compat,
                    model=fallback_model,
                    latency_ms=_ms(started),
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            accumulate, finalize, on_error = _openai_stream_handlers(
                recorder, cfg, request_meta, kwargs, fallback_model, started=started, provider=compat
            )
            return _RecordingStream(
                stream,
                accumulate=accumulate,
                finalize=finalize,
                on_error=on_error,
                started=started,
                skip_yield=_openai_usage_only_chunk if usage_injected else None,
            )
        try:
            recorder.budget_gate.check(payload=kwargs)
            response = original_create(*args, **kwargs)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_error(
                recorder,
                cfg,
                provider=compat,
                model=str(kwargs.get("model", "unknown")),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=kwargs,
            )
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        _record_success_openai(
            recorder,
            cfg,
            response,
            provider=compat,
            latency_ms=latency_ms,
            request_meta=request_meta,
            payload=kwargs,
            capture=_capture_chat_content(cfg, kwargs, response),
        )
        return response

    completions.create = wrapped_create  # type: ignore[method-assign]
    return True


def _build_request_meta(kwargs: dict[str, Any]) -> RequestMeta:
    return RequestMeta(
        messages_count=len(kwargs["messages"]) if isinstance(kwargs.get("messages"), list) else None,
        temperature=kwargs.get("temperature"),
        max_tokens=kwargs.get("max_tokens") or kwargs.get("max_completion_tokens"),
    )


def _pick_end_user_id(provider: Provider, payload: Any) -> str | None:
    """Extract the provider-specific opaque end-user identifier.

    Only fields designed to be opaque are read, per provider:
      - OpenAI:    safety_identifier (OpenAI's recommended stable identifier; hashing recommended)
      - Anthropic: metadata.user_id (spec forbids PII, requires opaque values, max 256 chars)
    OpenAI's legacy ``user`` field is excluded: it easily contains PII (emails / raw
    IDs) and auto-forwarding it could leak data beyond consent (pass an explicit
    tags["userId"] if needed). The provider is branched explicitly; Gemini / Mistral
    always return None (never accidentally picking up another provider's field name).
    Values are truncated to 256 characters to match the backend limit.
    """
    if not isinstance(payload, dict):
        return None
    cand: Any = None
    if provider == "openai":
        sid = payload.get("safety_identifier")
        if isinstance(sid, str) and sid:
            cand = sid
    elif provider == "anthropic":
        meta = payload.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("user_id"), str) and meta["user_id"]:
            cand = meta["user_id"]
    if isinstance(cand, str) and cand:
        return cand[:256]
    return None


def _build_tags(cfg: ArgosvixConfig, provider: Provider, payload: Any = None) -> dict[str, str]:
    """Build the tags for a record.

    Starting from cfg.tags, the userId is filled in from the provider-specific field
    unless capture_user_id is False. An explicit tags["userId"] takes precedence
    (it is never overwritten).
    """
    tags = dict(cfg.tags)
    if getattr(cfg, "capture_user_id", True) and "userId" not in tags:
        native = _pick_end_user_id(provider, payload)
        if native is not None:
            tags["userId"] = native
    # Inside with_prompt(), the prompt tag ({name}@v{version}) is attached
    # automatically. An explicit tags["prompt"] wins (never overwritten). This is the
    # foundation for per-version quality/cost comparison.
    if "prompt" not in tags:
        ambient_prompt = get_ambient_prompt_tag()
        if ambient_prompt is not None:
            tags["prompt"] = ambient_prompt
    return tags


def _resolve_trace_fields(cfg: ArgosvixConfig) -> dict[str, Any]:
    """Resolve trace_id / span_id / parent_span_id for a record.

    trace_id precedence: explicit cfg.trace_id, then ambient (inside with_trace).
    Calls belonging to a trace have their own span_id (they become trace nodes), so
    one is generated when unspecified. Parent precedence: explicit
    cfg.parent_span_id, then the ambient span (None when directly under the trace).
    Standalone calls with no trace context keep the previous behavior (only explicit
    values are carried). auto_context=False ignores the ambient context.
    """
    ambient = None
    if getattr(cfg, "auto_context", True):
        ambient = get_ambient_trace_context()
    trace_id = cfg.trace_id or (ambient.trace_id if ambient else None)
    if trace_id is not None:
        span_id = cfg.span_id or generate_id()
        parent_span_id = cfg.parent_span_id or (ambient.span_id if ambient else None)
    else:
        span_id = cfg.span_id
        parent_span_id = cfg.parent_span_id
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_span_id": parent_span_id,
        # Session identifier (explicit config only). The backend rejects empty
        # strings, so only truthy values are carried — equivalent to the TS
        # `if (config.sessionId)`.
        "session_id": cfg.session_id or None,
    }


def _snapshot_user_fields(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Prevent userId mix-ups after an await.

    ``**kwargs`` snapshots top-level values (safety_identifier etc.) at call time,
    but Anthropic's ``metadata`` is a nested dict that shares a reference with the
    caller. If the caller reuses and mutates the same dict after the call, the
    record's userId would become last-write-wins, so we shallow-copy at the entry
    point to pin the values as of entry (matching the TS behavior of finalizing
    callTags at entry).
    """
    meta = kwargs.get("metadata")
    if isinstance(meta, dict):
        return {**kwargs, "metadata": dict(meta)}
    return kwargs


## ----------------------------------------------------------------------
## capture_content extraction helpers (opt-in plaintext storage, Pro and above)
##
## Only when cfg.capture_content is True, the prompt / completion bodies are
## extracted from each provider's request / response shapes. Non-streaming calls
## extract from the response on the success path; streaming calls attach the body
## from accumulated text deltas in the existing stream finalize. Bodies pass through
## redact_pii before being set on the record (same policy as error strings).
## Extraction failures yield None (no exceptions leak).
## ----------------------------------------------------------------------


def _attr(obj: Any, key: str) -> Any:
    """Read safely from either an object attribute or a dict key (handles provider SDK shape differences)."""
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _safe_json(value: Any) -> str | None:
    try:
        return json.dumps(value, ensure_ascii=False)
    except Exception:
        return None


def _extract_messages_prompt_body(kwargs: dict[str, Any]) -> str | None:
    """Carry the messages array (the shape shared by OpenAI Chat / Anthropic / Mistral) as a JSON string."""
    messages = kwargs.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    return _safe_json(messages)


def _extract_openai_chat_completion_body(response: Any) -> str | None:
    """choices[0].message.content (a str is used as-is; a multi-modal list becomes a JSON string)."""
    try:
        choices = _attr(response, "choices")
        if not isinstance(choices, (list, tuple)) or not choices:
            return None
        content = _attr(_attr(choices[0], "message"), "content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return _safe_json(content)
        return None
    except Exception:
        return None


def _extract_anthropic_completion_body(response: Any) -> str | None:
    """Join the text of content blocks with type=="text" (falls back to the whole content as JSON)."""
    try:
        content = _attr(response, "content")
        if not isinstance(content, (list, tuple)) or not content:
            return None
        texts: list[str] = []
        for block in content:
            if _attr(block, "type") == "text":
                text = _attr(block, "text")
                if isinstance(text, str):
                    texts.append(text)
        if texts:
            return "\n".join(texts)
        return _safe_json(list(content))
    except Exception:
        return None


def _extract_gemini_prompt_body(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
    """Carry contents (from kwargs; positional for the legacy GenerativeModel) as a string."""
    contents = kwargs.get("contents")
    if contents is None and args:
        contents = args[0]
    if contents is None:
        return None
    if isinstance(contents, str):
        return contents
    return _safe_json(contents)


def _extract_gemini_completion_body(response: Any) -> str | None:
    """Join the text of candidates[0].content.parts[] (falls back to parts as a JSON string)."""
    try:
        candidates = _attr(response, "candidates")
        if not isinstance(candidates, (list, tuple)) or not candidates:
            return None
        parts = _attr(_attr(candidates[0], "content"), "parts")
        if not isinstance(parts, (list, tuple)):
            return None
        texts: list[str] = []
        for p in parts:
            text = _attr(p, "text")
            if isinstance(text, str):
                texts.append(text)
        if texts:
            return "\n".join(texts)
        return _safe_json(list(parts))
    except Exception:
        return None


def _extract_openai_tool_calls(response: Any) -> list[dict[str, Any]] | None:
    """Extract name + arguments from OpenAI chat message.tool_calls (equivalent to the TS SDK)."""
    choices = (
        response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    )
    if not choices:
        return None
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else getattr(first, "message", None)
    if message is None:
        return None
    tool_calls = (
        message.get("tool_calls") if isinstance(message, dict) else getattr(message, "tool_calls", None)
    )
    if not tool_calls:
        return None
    out: list[dict[str, Any]] = []
    for tc in tool_calls:
        fn = tc.get("function") if isinstance(tc, dict) else getattr(tc, "function", None)
        if fn is None:
            continue
        name = fn.get("name") if isinstance(fn, dict) else getattr(fn, "name", None)
        args = fn.get("arguments") if isinstance(fn, dict) else getattr(fn, "arguments", None)
        entry: dict[str, Any] = {"name": name if isinstance(name, str) else "unknown"}
        if args is not None:
            # Objects that json.dumps cannot serialize must not break the host
            # (same as the TS safeStringify). When serialization fails, drop
            # arguments and keep only {name}.
            serialized = args if isinstance(args, str) else _safe_json(args)
            if serialized is not None:
                entry["arguments"] = serialized
        out.append(entry)
    return out or None


def _extract_openai_responses_prompt_body(kwargs: dict[str, Any]) -> str | None:
    """Use the Responses API input as the prompt body (a str as-is; arrays/structures as JSON)."""
    inp = kwargs.get("input")
    if inp is None:
        return None
    return inp if isinstance(inp, str) else _safe_json(inp)


def _extract_openai_responses_completion_body(response: Any) -> str | None:
    """Output text of the Responses API. Prefers output_text; otherwise walks output[]."""
    ot = getattr(response, "output_text", None)
    if isinstance(ot, str) and ot:
        return ot
    output = getattr(response, "output", None)
    if not output:
        return None
    parts: list[str] = []
    for item in output:
        content = (
            item.get("content") if isinstance(item, dict) else getattr(item, "content", None)
        )
        if not content:
            continue
        for c in content:
            text = c.get("text") if isinstance(c, dict) else getattr(c, "text", None)
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts) or None


def _extract_openai_responses_tool_calls(response: Any) -> list[dict[str, Any]] | None:
    """Extract name+arguments of type=='function_call' items from the Responses API output[]."""
    output = getattr(response, "output", None)
    if not output:
        return None
    out: list[dict[str, Any]] = []
    for item in output:
        itype = item.get("type") if isinstance(item, dict) else getattr(item, "type", None)
        if itype != "function_call":
            continue
        name = item.get("name") if isinstance(item, dict) else getattr(item, "name", None)
        args = item.get("arguments") if isinstance(item, dict) else getattr(item, "arguments", None)
        entry: dict[str, Any] = {"name": name if isinstance(name, str) else "unknown"}
        if args is not None:
            serialized = args if isinstance(args, str) else _safe_json(args)
            if serialized is not None:
                entry["arguments"] = serialized
        out.append(entry)
    return out or None


def _capture_responses_content(
    cfg: ArgosvixConfig, kwargs: dict[str, Any], response: Any
) -> dict[str, Any] | None:
    """capture_content extraction for the Responses API (TS parity)."""
    if getattr(cfg, "capture_content", False) is not True:
        return None
    return _capture_bodies(
        _extract_openai_responses_prompt_body(kwargs),
        _extract_openai_responses_completion_body(response),
        tool_calls=_extract_openai_responses_tool_calls(response),
    )


def _responses_stream_handlers(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    request_meta: RequestMeta,
    payload: Any,
    fallback_model: str,
    started: float | None = None,
    provider: Provider = "openai",
) -> tuple[Any, Any, Any]:
    """Accumulation + record handlers for OpenAI Responses streaming.

    Accumulates deltas from response.output_text.delta; tokens are finalized from
    response.usage on response.completed (input_tokens/output_tokens/details).
    An early close is recorded as truncated with 0 tokens.
    """
    state: dict[str, Any] = {
        "model": fallback_model,
        "usage": None,
        "ttft_ms": None,
        "saw_completed": False,
        "incomplete": False,
        "stream_error": None,
    }
    entry_ctx = get_ambient_trace_context()
    entry_prompt = get_ambient_prompt_tag()
    capture: _StreamCapture | None = None
    if getattr(cfg, "capture_content", False) is True:
        prompt_body = (
            _extract_openai_responses_prompt_body(payload) if isinstance(payload, dict) else None
        )
        capture = _StreamCapture(prompt_body)

    def _ev(event: Any, key: str) -> Any:
        return event.get(key) if isinstance(event, dict) else getattr(event, key, None)

    def accumulate(event: Any) -> None:
        etype = _ev(event, "type")
        # Body deltas: both output_text and refusal (refusal bodies used to be missed).
        if etype in ("response.output_text.delta", "response.refusal.delta"):
            delta = _ev(event, "delta")
            if isinstance(delta, str):
                if state["ttft_ms"] is None and started is not None and delta:
                    state["ttft_ms"] = int((time.perf_counter() - started) * 1000)
                if capture is not None:
                    capture.acc.push(delta)
        elif etype in ("response.completed", "response.incomplete"):
            resp = _ev(event, "response")
            if resp is not None:
                model = resp.get("model") if isinstance(resp, dict) else getattr(resp, "model", None)
                if model:
                    state["model"] = model
                usage = resp.get("usage") if isinstance(resp, dict) else getattr(resp, "usage", None)
                if usage is not None:
                    state["usage"] = usage
            # Completion-event flag (completed is normal; incomplete is treated as cut off midway).
            state["saw_completed"] = True
            state["incomplete"] = etype == "response.incomplete"
        elif etype in ("error", "response.failed"):
            # Record terminal failures that arrive as stream events (not thrown
            # exceptions). Ignoring these used to misrecord them as 0-token successes.
            resp = _ev(event, "response")
            msg = None
            if etype == "error":
                msg = _ev(event, "message") or _ev(event, "code")
            elif resp is not None:
                err = resp.get("error") if isinstance(resp, dict) else getattr(resp, "error", None)
                msg = (
                    (err.get("message") if isinstance(err, dict) else getattr(err, "message", None))
                    if err is not None
                    else None
                )
            state["stream_error"] = str(msg) if msg else "responses stream error event"

    def finalize(latency_ms: int, completed: bool = True) -> None:
        # A terminal error that arrived as a stream event becomes an error record,
        # suppressing the success record.
        if state["stream_error"] is not None:
            on_error(RuntimeError(state["stream_error"]), latency_ms)
            return
        # No completed event observed, or incomplete: not a clean success.
        # Lean the capture toward truncated (the body gets a truncation marker).
        truncated = (not completed) or (not state["saw_completed"]) or state["incomplete"]
        usage = state["usage"]

        def _u(key: str, default: int = 0) -> int:
            if usage is None:
                return default
            if isinstance(usage, dict):
                return int(usage.get(key, default) or default)
            return int(getattr(usage, key, default) or default)

        prompt_tokens = _u("input_tokens")
        completion_tokens = _u("output_tokens")
        total_tokens = _u("total_tokens", prompt_tokens + completion_tokens)
        cached_read = 0
        details = None if usage is None else (
            usage.get("input_tokens_details") if isinstance(usage, dict)
            else getattr(usage, "input_tokens_details", None)
        )
        cached_read = _detail_int(details, "cached_tokens")
        cost, cache_savings = calculate_cost_with_cache(
            provider, state["model"], prompt_tokens, completion_tokens, cached_read, 0
        )
        record = LlmCallRecord(
            id=generate_id(),
            provider=provider,
            model=state["model"],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=cost,
            latency_ms=latency_ms,
            timestamp=now_iso(),
            tags=_build_tags(cfg, provider, payload),
            request_meta=request_meta,
            **_resolve_trace_fields(cfg),
            cached_read_tokens=cached_read or None,
            cache_savings_usd=cache_savings or None,
            ttft_ms=state["ttft_ms"],
            **(capture.bodies(truncated) if capture is not None else {}),
        )
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            recorder.record(record)

    def on_error(exc: Exception, latency_ms: int) -> None:
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_error(
                recorder,
                cfg,
                provider=provider,
                model=str(state["model"] or "unknown"),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(True) if capture is not None else None,
            )

    return accumulate, finalize, on_error


# Plaintext body limit of the backend ingest (equal to MAX_PLAINTEXT_BODY_BYTES =
# 64 * 1024 in the backend ingest code). The backend checks JS `promptBody.length`,
# which counts UTF-16 code units, so the Python side counts UTF-16 code units too
# (neither Python len()'s code points nor UTF-8 bytes; non-BMP characters such as
# emoji are 1 code point = 2 units).
_INGEST_MAX_BODY_UNITS = 64 * 1024
# Same format as the streaming capture (_STREAM_TRUNCATED_MARKER). All characters BMP = 12 units.
_BODY_TRUNCATED_MARKER = "…[truncated]"


def _truncate_body_for_ingest(text: str) -> str:
    """Truncate the body before sending. The backend rejects over-limit records
    outright, so records with 64KB-256KB bodies used to disappear silently. Fit
    within the limit including the marker, and never split a surrogate pair at the
    cut point (a lone surrogate breaks JSON encoding).

    Encoding uses surrogatepass: Python str may legally contain lone surrogates
    (e.g. from lossy upstream decoding), and a strict encode would raise
    UnicodeEncodeError here — turning a capture into a lost record. surrogatepass
    keeps the count in UTF-16 code units (matching the backend's string.length
    check) without ever throwing."""
    data = text.encode("utf-16-le", "surrogatepass")
    if len(data) <= _INGEST_MAX_BODY_UNITS * 2:
        return text
    keep_bytes = (_INGEST_MAX_BODY_UNITS - len(_BODY_TRUNCATED_MARKER)) * 2
    cut = data[:keep_bytes]
    # If the unit just before the cut point is a high surrogate (mid-pair), cut one unit earlier.
    last_unit = int.from_bytes(cut[-2:], "little")
    if 0xD800 <= last_unit <= 0xDBFF:
        cut = cut[:-2]
    return cut.decode("utf-16-le", "surrogatepass") + _BODY_TRUNCATED_MARKER


def _capture_bodies(
    prompt_body: str | None,
    completion_body: str | None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Redact the extracted bodies while tallying the redaction audit fields
    (pii_redacted / redaction_metadata) and shape them into additional record fields
    (parity with the TS recorder.sanitizeContent). tool_calls belongs to the
    capture_content opt-in surface (same as TS); its arguments are redacted and carried."""
    out: dict[str, Any] = {}
    counts: dict[str, int] = {}
    if prompt_body is not None:
        text, c = redact_pii_with_counts(prompt_body)
        # Truncate after redaction (replacement changes the length, so judge by the final sent length).
        out["prompt_body"] = _truncate_body_for_ingest(text)
        counts = merge_redaction_counts(counts, c)
    if completion_body is not None:
        text, c = redact_pii_with_counts(completion_body)
        out["completion_body"] = _truncate_body_for_ingest(text)
        counts = merge_redaction_counts(counts, c)
    if tool_calls:
        redacted_calls: list[dict[str, Any]] = []
        for call in tool_calls:
            entry: dict[str, Any] = {"name": call.get("name", "unknown")}
            args = call.get("arguments")
            if isinstance(args, str):
                text, c = redact_pii_with_counts(args)
                entry["arguments"] = text
                counts = merge_redaction_counts(counts, c)
            redacted_calls.append(entry)
        out["tool_calls"] = redacted_calls
    if has_any_redaction(counts):
        out["pii_redacted"] = True
        # Include the SDK version as the redactor so the backend can audit which
        # version performed the redaction (a tracking axis for cases where an older
        # version missed a newer pattern; the SDK version is not PII).
        out["redaction_metadata"] = {
            **counts,
            "redactor": f"argosvix-python-sdk@{get_version()}",
        }
    return out


def _capture_chat_content(
    cfg: ArgosvixConfig, kwargs: dict[str, Any], response: Any
) -> dict[str, Any] | None:
    """capture_content extraction for OpenAI Chat / Mistral-compatible shapes (messages / choices)."""
    if getattr(cfg, "capture_content", False) is not True:
        return None
    return _capture_bodies(
        _extract_messages_prompt_body(kwargs),
        _extract_openai_chat_completion_body(response),
        tool_calls=_extract_openai_tool_calls(response),
    )


def _capture_anthropic_content(
    cfg: ArgosvixConfig, kwargs: dict[str, Any], response: Any
) -> dict[str, str] | None:
    if getattr(cfg, "capture_content", False) is not True:
        return None
    return _capture_bodies(
        _extract_messages_prompt_body(kwargs),
        _extract_anthropic_completion_body(response),
    )


def _capture_gemini_content(
    cfg: ArgosvixConfig, args: tuple[Any, ...], kwargs: dict[str, Any], response: Any
) -> dict[str, str] | None:
    if getattr(cfg, "capture_content", False) is not True:
        return None
    return _capture_bodies(
        _extract_gemini_prompt_body(args, kwargs),
        _extract_gemini_completion_body(response),
    )


## ----------------------------------------------------------------------
## Streaming plaintext capture
##
## The promptBody is snapshotted at the stream entry point using the existing
## extraction functions (co-located with the prompt-tag entry snapshot); the
## completionBody is obtained simply by adding text-delta accumulation to the
## existing stream handlers (which already observe every chunk for usage
## aggregation) — no new interception points are introduced. Redaction is applied
## as before via _capture_bodies at attach time.
## ----------------------------------------------------------------------

# Accumulation buffer cap (262,144 bytes = 256KB). Consistent with the ingest-side
# body limit. Structurally prevents a runaway stream from letting the wrapper eat
# the host app's memory.
_STREAM_CAPTURE_MAX_BYTES = 262_144
_STREAM_TRUNCATED_MARKER = "…[truncated]"


class _StreamTextAccumulator:
    """Accumulation buffer for streaming text deltas.

    Excess beyond the 256KB cap is dropped, and result() returns the body with a
    truncation marker appended.
    """

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._bytes = 0
        self._truncated = False

    def push(self, text: Any) -> None:
        if not isinstance(text, str) or not text or self._truncated:
            return
        encoded = text.encode("utf-8")
        if self._bytes + len(encoded) <= _STREAM_CAPTURE_MAX_BYTES:
            self._parts.append(text)
            self._bytes += len(encoded)
            return
        # A delta that straddles the cap is appended only as far as it fits
        # (character boundaries protected via decode with errors ignored);
        # everything after is dropped.
        remaining = _STREAM_CAPTURE_MAX_BYTES - self._bytes
        if remaining > 0:
            head = encoded[:remaining].decode("utf-8", errors="ignore")
            if head:
                self._parts.append(head)
                self._bytes += len(head.encode("utf-8"))
        self._truncated = True

    def result(self, interrupted: bool = False) -> str | None:
        """The accumulated body (None when empty, so it is omitted from the record).

        interrupted forces the marker when returning the body-so-far after an
        exception or a mid-stream cutoff.
        """
        if not self._parts:
            return None
        body = "".join(self._parts)
        if self._truncated or interrupted:
            return body + _STREAM_TRUNCATED_MARKER
        return body


class _StreamCapture:
    """Prompt body snapshotted at the stream entry point plus delta accumulation (created only when capture_content=True)."""

    def __init__(self, prompt_body: str | None) -> None:
        self.prompt_body = prompt_body
        self.acc = _StreamTextAccumulator()

    def bodies(self, interrupted: bool) -> dict[str, str]:
        """Capture dict for the finalize / error record (redact_pii is applied inside _capture_bodies)."""
        return _capture_bodies(self.prompt_body, self.acc.result(interrupted))


def _extract_openai_stream_delta_text(chunk: Any) -> str | None:
    """choices[0].delta.content of an OpenAI Chat / compatible stream chunk (strings only)."""
    choices = _attr(chunk, "choices")
    if not isinstance(choices, (list, tuple)) or not choices:
        return None
    content = _attr(_attr(choices[0], "delta"), "content")
    if isinstance(content, str) and content:
        return content
    return None


def _extract_anthropic_stream_delta_text(event: Any) -> str | None:
    """delta.text of an Anthropic content_block_delta (type=text_delta only; tool arguments are excluded)."""
    if _attr(event, "type") != "content_block_delta":
        return None
    delta = _attr(event, "delta")
    if _attr(delta, "type") != "text_delta":
        return None
    text = _attr(delta, "text")
    if isinstance(text, str) and text:
        return text
    return None


def _extract_gemini_stream_chunk_text(chunk: Any) -> str | None:
    """Text delta of a Gemini stream chunk.

    In the new google-genai, chunk.text is a str property; in the legacy
    google-generativeai, .text is a property that can raise (e.g. with no
    candidates), so it is read defensively. When neither yields text, the
    candidates[0].content.parts[].text values are concatenated (no JSON fallback).
    """
    try:
        text = getattr(chunk, "text", None) if not isinstance(chunk, dict) else chunk.get("text")
    except Exception:
        text = None
    if callable(text):
        try:
            text = text()
        except Exception:
            text = None
    if isinstance(text, str) and text:
        return text
    try:
        candidates = _attr(chunk, "candidates")
        if not isinstance(candidates, (list, tuple)) or not candidates:
            return None
        parts = _attr(_attr(candidates[0], "content"), "parts")
        if not isinstance(parts, (list, tuple)):
            return None
        texts: list[str] = []
        for p in parts:
            part_text = _attr(p, "text")
            if isinstance(part_text, str) and part_text:
                texts.append(part_text)
        return "".join(texts) if texts else None
    except Exception:
        return None


@_best_effort
def _record_success_openai(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    response: Any,
    *,
    latency_ms: int,
    request_meta: RequestMeta,
    payload: Any = None,
    ttft_ms: int | None = None,
    capture: dict[str, str] | None = None,
    provider: Provider = "openai",
) -> None:
    """Extract tokens + model from OpenAI ChatCompletion response and record."""
    model = getattr(response, "model", None) or "unknown"
    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    total_tokens = int(getattr(usage, "total_tokens", prompt_tokens + completion_tokens) or 0)
    # Prompt caching: OpenAI includes cached tokens within prompt_tokens (a subset).
    cached_read = _openai_cached_tokens(usage)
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
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, provider, payload),
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        cached_read_tokens=cached_read or None,
        cache_savings_usd=cache_savings or None,
        ttft_ms=ttft_ms,
        **_openai_rich_tokens(usage),
        **(capture or {}),
    )
    recorder.record(record)


@_best_effort
def _record_success_openai_responses(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    response: Any,
    *,
    latency_ms: int,
    request_meta: RequestMeta,
    payload: Any = None,
    capture: dict[str, Any] | None = None,
    provider: Provider = "openai",
) -> None:
    """Extract tokens + model from OpenAI Responses API response and record.

    The Responses usage shape differs from chat.completions: input_tokens /
    output_tokens / total_tokens, with cached in input_tokens_details.cached_tokens
    and reasoning in output_tokens_details.reasoning_tokens. Reasoning is assumed to
    be included in output and is not double-counted as separately billed.
    """
    model = getattr(response, "model", None) or "unknown"
    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    total_tokens = int(getattr(usage, "total_tokens", prompt_tokens + completion_tokens) or 0)
    cached_read = _detail_int(getattr(usage, "input_tokens_details", None), "cached_tokens")
    reasoning = _detail_int(getattr(usage, "output_tokens_details", None), "reasoning_tokens")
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
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, provider, payload),
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        cached_read_tokens=cached_read or None,
        cache_savings_usd=cache_savings or None,
        reasoning_tokens=reasoning or None,
        **(capture or {}),
    )
    recorder.record(record)


def _warn_responses_stream_once() -> None:
    """Warn only once for Responses stream=True (the gate has run; only recording is unsupported)."""
    key = "openai-responses-stream"
    if key in _warned_stream_providers:
        return
    _warned_stream_providers.add(key)
    try:
        logger.warning(
            "argosvix wrap(openai): Responses API stream=True calls are gated but not yet "
            "recorded (usage arrives only at stream completion via response.completed events). "
            "Non-stream Responses calls are fully recorded. Stream recording is planned."
        )
    except Exception:  # noqa: BLE001 - never break the host call on an exception from a customer's custom logging handler
        pass


def _wrap_openai_responses(client: Any, recorder: Recorder, cfg: ArgosvixConfig) -> bool:
    """Wrap the OpenAI Responses API (client.responses.create).

    Non-streaming: record + gate. Streaming: the gate always runs (budget controls
    are never bypassed), while recording is being introduced gradually and stays a
    once-warn for now (Responses streams need a dedicated handler for the
    output_text.delta / completed event sequence, and cramming it into one release
    without real-API validation would be a new source of bugs).
    """
    responses = getattr(client, "responses", None)
    if responses is None or not hasattr(responses, "create"):
        return False
    compat = cfg.provider or _resolve_openai_compat_provider(client)
    original_create = responses.create

    def _build_responses_meta(kwargs: dict[str, Any]) -> RequestMeta:
        return RequestMeta(
            messages_count=None,
            temperature=kwargs.get("temperature"),
            max_tokens=kwargs.get("max_output_tokens"),
        )

    if _is_async_callable(original_create):

        async def wrapped_responses_async(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            request_meta = _build_responses_meta(kwargs)
            model = str(kwargs.get("model", "unknown"))
            if kwargs.get("stream"):
                await _gate_check_for_stream_async(
                    recorder, cfg, provider=compat, model=model,
                    request_meta=request_meta, payload=kwargs,
                )
                stream = await original_create(*args, **kwargs)
                if not _looks_like_stream(stream, aio=True):
                    _warn_responses_stream_once()
                    return stream
                accumulate, finalize, on_error = _responses_stream_handlers(
                    recorder, cfg, request_meta, kwargs, model, started=started, provider=compat
                )
                return _AsyncRecordingStream(
                    stream, accumulate=accumulate, finalize=finalize,
                    on_error=on_error, started=started,
                )
            try:
                await recorder.budget_gate.check_async(model=model, payload=kwargs)
                response = await original_create(*args, **kwargs)
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                _record_error(
                    recorder, cfg, provider=compat, model=model,
                    latency_ms=latency_ms, exc=exc, request_meta=request_meta, payload=kwargs,
                )
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_success_openai_responses(
                recorder,
                cfg, response, provider=compat,
                latency_ms=latency_ms, request_meta=request_meta, payload=kwargs,
                capture=_capture_responses_content(cfg, kwargs, response),
            )
            return response

        responses.create = wrapped_responses_async  # type: ignore[method-assign]
        return True

    def wrapped_responses(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        request_meta = _build_responses_meta(kwargs)
        model = str(kwargs.get("model", "unknown"))
        if kwargs.get("stream"):
            _gate_check_for_stream(
                recorder, cfg, provider=compat, model=model,
                request_meta=request_meta, payload=kwargs,
            )
            stream = original_create(*args, **kwargs)
            if not _looks_like_stream(stream, aio=False):
                _warn_responses_stream_once()
                return stream
            accumulate, finalize, on_error = _responses_stream_handlers(
                recorder, cfg, request_meta, kwargs, model, started=started, provider=compat
            )
            return _RecordingStream(
                stream, accumulate=accumulate, finalize=finalize,
                on_error=on_error, started=started,
            )
        try:
            recorder.budget_gate.check(payload=kwargs)
            response = original_create(*args, **kwargs)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_error(
                recorder, cfg, provider=compat, model=model,
                latency_ms=latency_ms, exc=exc, request_meta=request_meta, payload=kwargs,
            )
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        _record_success_openai_responses(
            recorder,
            cfg, response, provider=compat,
            latency_ms=latency_ms, request_meta=request_meta, payload=kwargs,
            capture=_capture_responses_content(cfg, kwargs, response),
        )
        return response

    responses.create = wrapped_responses  # type: ignore[method-assign]
    return True


def _openai_cached_tokens(usage: Any) -> int:
    """OpenAI usage.prompt_tokens_details.cached_tokens (handles both object and dict).

    Moonshot Kimi (OpenAI-compatible) reports the same value at the top level of
    usage as ``cached_tokens`` instead — read both (platform.kimi.ai/docs/api/chat,
    verified 2026-07-17).
    """
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        if isinstance(details, dict):
            value = details.get("cached_tokens", 0) or 0
        else:
            value = getattr(details, "cached_tokens", 0) or 0
        if value:
            return int(value)
    if isinstance(usage, dict):
        return int(usage.get("cached_tokens", 0) or 0)
    return int(getattr(usage, "cached_tokens", 0) or 0)


def _detail_int(details: Any, key: str) -> int:
    """Read a number from a usage *_tokens_details (handles both object and dict; missing is 0)."""
    if details is None:
        return 0
    if isinstance(details, dict):
        return int(details.get(key, 0) or 0)
    return int(getattr(details, key, 0) or 0)


def _delta_has_output(delta: Any) -> bool:
    """Whether a streaming delta carries a "first token" (body / tool / audio / refusal).
    False for a leading role-only delta (so TTFT is measured correctly). Handles both object and dict."""

    def _get(key: str) -> Any:
        if isinstance(delta, dict):
            return delta.get(key)
        return getattr(delta, key, None)

    content = _get("content")
    if isinstance(content, str) and content:
        return True
    refusal = _get("refusal")
    if isinstance(refusal, str) and refusal:
        return True
    return _get("tool_calls") is not None or _get("function_call") is not None or _get("audio") is not None


def _openai_rich_tokens(usage: Any) -> dict[str, int]:
    """Extract reasoning / audio tokens from OpenAI usage (keys with 0 are omitted).
    audio is the sum of input (prompt) and output (completion)."""
    out: dict[str, int] = {}
    comp = getattr(usage, "completion_tokens_details", None)
    prompt = getattr(usage, "prompt_tokens_details", None)
    reasoning = _detail_int(comp, "reasoning_tokens")
    if reasoning > 0:
        out["reasoning_tokens"] = reasoning
    audio = _detail_int(prompt, "audio_tokens") + _detail_int(comp, "audio_tokens")
    if audio > 0:
        out["audio_tokens"] = audio
    return out


@_best_effort
def _record_error(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    *,
    provider: Provider,
    model: str,
    latency_ms: int,
    exc: Exception,
    request_meta: RequestMeta,
    payload: Any = None,
    capture: dict[str, str] | None = None,
) -> None:
    details = _extract_error_details(exc)
    record = LlmCallRecord(
        id=generate_id(),
        provider=provider,
        model=model,
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        cost_usd=0.0,
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, provider, payload),
        # Provider error messages can contain fragments of customer prompts / PII,
        # so they are always redacted before being sent to the backend (same policy
        # as the TS recorder).
        error=redact_pii(str(exc))[:500],
        error_details=details,
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        # Streaming plaintext capture: the body-so-far plus a truncation marker when
        # cut off by an exception.
        **(capture or {}),
    )
    recorder.record(record)


def _gate_check_for_stream(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    *,
    provider: Provider,
    model: str,
    request_meta: RequestMeta,
    payload: Any = None,
) -> None:
    """Gate check for the stream path. A block is also observed as an error record
    (matching the except handling on the non-stream path)."""
    try:
        recorder.budget_gate.check(model=model, payload=payload)
    except Exception as exc:
        _record_error(
            recorder,
            cfg,
            provider=provider,
            model=model,
            latency_ms=0,
            exc=exc,
            request_meta=request_meta,
            payload=payload,
        )
        raise


async def _gate_check_for_stream_async(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    *,
    provider: Provider,
    model: str,
    request_meta: RequestMeta,
    payload: Any = None,
) -> None:
    """Async version of _gate_check_for_stream."""
    try:
        await recorder.budget_gate.check_async(model=model, payload=payload)
    except Exception as exc:
        _record_error(
            recorder,
            cfg,
            provider=provider,
            model=model,
            latency_ms=0,
            exc=exc,
            request_meta=request_meta,
            payload=payload,
        )
        raise


## ----------------------------------------------------------------------
## Streaming support (parity with the TS SDK)
##
## The stream return value (iterator / async iterator) is wrapped in a transparent
## proxy. The proxy is itself an iterator holding one underlying stream (__next__ /
## __anext__ also pass through). Usage is accumulated from chunks, and the record is
## written exactly once on completion (StopIteration), exception, close, with-block
## exit, or GC — so billable calls are not lost even on an early break or client
## disconnect. Depending on the provider, usage arrives on the final chunk (OpenAI
## provides it only when the caller passes stream_options={"include_usage": True}).
## ----------------------------------------------------------------------


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


class _RecordingStream:
    """Transparent proxy for a synchronous stream. The proxy is itself an iterator.
    Records exactly once on completion / exception / close / with-block exit / GC.
    Attributes other than iteration are delegated to the original stream."""

    def __init__(
        self,
        stream: Any,
        *,
        accumulate: Any,
        finalize: Any,
        on_error: Any,
        started: float,
        skip_yield: Any = None,
    ) -> None:
        self._stream = stream
        self._iter: Any = None
        # When the context manager's __enter__ returns a different object, keep the
        # original object for exit delegation.
        self._ctx: Any = None
        self._accumulate = accumulate
        self._finalize = finalize
        self._on_error = on_error
        self._started = started
        self._recorded = False
        # Whether the stream ran to completion (consumed until StopIteration). Stays
        # False on early close / with-block exit / GC mid-termination, in which case
        # the streaming plaintext capture appends the truncation marker.
        self._completed = False
        self._lock = threading.Lock()
        # Predicate used when we injected include_usage, to keep the
        # observation-only usage-only chunk from reaching the host (that chunk is
        # only accumulated; its yield is skipped).
        self._skip_yield = skip_yield

    def _finish(self, exc: Exception | None = None) -> None:
        with self._lock:
            if self._recorded:
                return
            # If iteration never started (the stream was created but never
            # consumed), no real call happened, so do not record (prevents phantom
            # 0-token records).
            if exc is None and self._iter is None:
                self._recorded = True
                return
            self._recorded = True
        if exc is not None:
            self._on_error(exc, _ms(self._started))
        else:
            self._finalize(_ms(self._started), self._completed)

    def __iter__(self) -> Any:
        # Use a generator so that a break/return in a for loop runs finally->close.
        # With __iter__=self (a plain iterator), a consumer that keeps the stream
        # variable and breaks would never call close; _finish would be delayed until
        # GC and the record could be missing at flush time. With a generator, the
        # for loop's internal iterator reference is dropped on break, immediately
        # triggering close->record. __next__ is kept for direct next(stream)
        # compatibility (reusing the accumulate/skip_yield logic).
        try:
            while True:
                try:
                    chunk = self.__next__()
                except StopIteration:
                    return
                yield chunk
        finally:
            self.close()

    def __next__(self) -> Any:
        if self._iter is None:
            self._iter = iter(self._stream)
        while True:
            try:
                chunk = next(self._iter)
            except StopIteration:
                self._completed = True
                self._finish()
                raise
            except Exception as exc:
                self._finish(exc)
                raise
            # accumulate is also covered by try: when the wrapper itself throws
            # (e.g. SDK schema drift), record once as an error rather than a
            # success. Outside the try, _recorded would not be set and a wrong
            # success record would be written later.
            try:
                self._accumulate(chunk)
            except Exception as exc:
                self._finish(exc)
                raise
            # An injected usage-only chunk has already been observed (accumulated),
            # so skip yielding it to the host and continue.
            if self._skip_yield is not None and self._skip_yield(chunk):
                continue
            return chunk

    def close(self) -> None:
        # An explicit close mid-stream produces a partial record (once). close is
        # also delegated to the underlying stream.
        self._finish()
        target = self._ctx if self._ctx is not None else self._stream
        closer = getattr(target, "close", None)
        if closer is not None:
            closer()

    def __enter__(self) -> _RecordingStream:
        enter = getattr(self._stream, "__enter__", None)
        if enter is not None:
            self._ctx = self._stream  # keep the original context manager for exit delegation
            entered = enter()
            # If the underlying __enter__ returns a different object, iterate that from now on.
            if entered is not None and entered is not self:
                self._stream = entered
                self._iter = None
        return self

    def __exit__(self, *args: Any) -> Any:
        # Record once even on an early with-block exit (same loss prevention as break).
        self._finish()
        # Delegate exit to the object that was __enter__ed (so a CM that returns a
        # different iterator still gets closed).
        target = self._ctx if self._ctx is not None else self._stream
        exit_ = getattr(target, "__exit__", None)
        if exit_ is not None:
            return exit_(*args)
        return False

    def __del__(self) -> None:
        # Safety net for mid-terminations that never get closed (e.g. a bare break).
        # Best-effort; exceptions are swallowed.
        try:
            self._finish()
        except Exception:
            pass

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class _AsyncRecordingStream:
    """Transparent proxy for an asynchronous stream. The async version of _RecordingStream."""

    def __init__(
        self,
        stream: Any,
        *,
        accumulate: Any,
        finalize: Any,
        on_error: Any,
        started: float,
        skip_yield: Any = None,
    ) -> None:
        self._stream = stream
        self._iter: Any = None
        # When the context manager's __enter__ returns a different object, keep the
        # original object for exit delegation.
        self._ctx: Any = None
        self._accumulate = accumulate
        self._finalize = finalize
        self._on_error = on_error
        self._started = started
        self._recorded = False
        # Whether the stream ran to completion (same as the sync version; stays
        # False on cancel / mid-termination).
        self._completed = False
        self._lock = threading.Lock()
        # Predicate used when we injected include_usage, to keep the
        # observation-only usage-only chunk from reaching the host (that chunk is
        # only accumulated; its yield is skipped).
        self._skip_yield = skip_yield

    def _finish(self, exc: Exception | None = None) -> None:
        with self._lock:
            if self._recorded:
                return
            # If consumption never started, do not record (same phantom prevention
            # as the sync version).
            if exc is None and self._iter is None:
                self._recorded = True
                return
            self._recorded = True
        if exc is not None:
            self._on_error(exc, _ms(self._started))
        else:
            self._finalize(_ms(self._started), self._completed)

    def __aiter__(self) -> Any:
        # Turn into an async generator. Records on completion / exception /
        # `async with` exit / explicit `aclose()`.
        # Caveat: unlike sync, `async for e in stream: break` does not synchronously
        # await aclose() on disposal per Python semantics, so an immediate record
        # right after the break is not guaranteed (finally->aclose depends on the
        # event loop's asyncgen finalizer / GC). To record reliably on early
        # termination, use `async with stream:` or `await stream.aclose()`.
        # There is a __del__ fallback, but it is best-effort.
        async def _gen() -> Any:
            try:
                while True:
                    try:
                        chunk = await self.__anext__()
                    except StopAsyncIteration:
                        return
                    yield chunk
            finally:
                await self.aclose()

        return _gen()

    async def __anext__(self) -> Any:
        if self._iter is None:
            self._iter = self._stream.__aiter__()
        while True:
            try:
                chunk = await self._iter.__anext__()
            except StopAsyncIteration:
                self._completed = True
                self._finish()
                raise
            except BaseException as exc:
                # asyncio.CancelledError is a BaseException (client disconnect /
                # timeout / break-cancel). Cancellation types that are not Exception
                # mean "billed but interrupted", so they are recorded as a partial success.
                self._finish(exc if isinstance(exc, Exception) else None)
                raise
            try:
                self._accumulate(chunk)
            except Exception as exc:
                self._finish(exc)
                raise
            # An injected usage-only chunk is observation-only; skip yielding it to the host.
            if self._skip_yield is not None and self._skip_yield(chunk):
                continue
            return chunk

    async def aclose(self) -> None:
        self._finish()
        target = self._ctx if self._ctx is not None else self._stream
        closer = getattr(target, "aclose", None)
        if closer is not None:
            await closer()

    async def __aenter__(self) -> _AsyncRecordingStream:
        aenter = getattr(self._stream, "__aenter__", None)
        if aenter is not None:
            self._ctx = self._stream
            entered = await aenter()
            if entered is not None and entered is not self:
                self._stream = entered
                self._iter = None
        return self

    async def __aexit__(self, *args: Any) -> Any:
        self._finish()
        target = self._ctx if self._ctx is not None else self._stream
        aexit = getattr(target, "__aexit__", None)
        if aexit is not None:
            return await aexit(*args)
        return False

    def __del__(self) -> None:
        # Safety net for async paths where a bare break / cancel never triggers
        # aclose (best-effort, synchronous record).
        try:
            self._finish()
        except Exception:
            pass

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def _openai_usage_only_chunk(chunk: Any) -> bool:
    """Whether this is the usage-only chunk (usage present / choices empty) that OpenAI
    appends when include_usage is injected. Used only when we injected it, to keep the
    chunk observation-only and away from the host."""
    if getattr(chunk, "usage", None) is None:
        return False
    return not getattr(chunk, "choices", None)


def _openai_stream_handlers(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    request_meta: RequestMeta,
    payload: Any,
    fallback_model: str,
    started: float | None = None,
    provider: Provider = "openai",
) -> tuple[Any, Any, Any]:
    """Accumulation + record handlers for OpenAI / Mistral-compatible streams (usage taken from the final chunk)."""
    state: dict[str, Any] = {
        "model": fallback_model,
        "usage": None,
        "provider": provider,
        "ttft_ms": None,
    }
    # Snapshot the trace context at entry (when ambient is enabled) and re-pin it at finalize.
    entry_ctx = get_ambient_trace_context()
    # Prompt propagation: the prompt tag is also snapshotted at entry (so even when
    # consumed outside with_prompt / inside a different prompt, the version at entry
    # is recorded — same approach as the trace entry snapshot).
    entry_prompt = get_ambient_prompt_tag()
    # Streaming plaintext capture: the promptBody is fixed with the same entry-snapshot pattern.
    capture: _StreamCapture | None = None
    if getattr(cfg, "capture_content", False) is True:
        prompt_body = _extract_messages_prompt_body(payload) if isinstance(payload, dict) else None
        capture = _StreamCapture(prompt_body)

    def accumulate(chunk: Any) -> None:
        model = getattr(chunk, "model", None)
        if model:
            state["model"] = model
        # TTFT: the first chunk carrying body / tool / audio content is the first
        # token. Not set on a leading role-only chunk (so TTFT is not underestimated).
        if state["ttft_ms"] is None and started is not None:
            choices = getattr(chunk, "choices", None)
            if choices:
                first = choices[0] if len(choices) > 0 else None
                delta = getattr(first, "delta", None) if first is not None else None
                if delta is not None and _delta_has_output(delta):
                    state["ttft_ms"] = int((time.perf_counter() - started) * 1000)
        if capture is not None:
            capture.acc.push(_extract_openai_stream_delta_text(chunk))
        usage = getattr(chunk, "usage", None)
        if usage is not None:
            state["usage"] = usage

    def finalize(latency_ms: int, completed: bool = True) -> None:
        shim = SimpleNamespace(model=state["model"], usage=state["usage"])
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_success_openai(
                recorder,
                cfg,
                shim,
                provider=provider,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=payload,
                ttft_ms=state["ttft_ms"],
                # A mid-stream cutoff (completed=False) yields the body-so-far plus a truncation marker.
                capture=capture.bodies(not completed) if capture is not None else None,
            )

    def on_error(exc: Exception, latency_ms: int) -> None:
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_error(
                recorder,
                cfg,
                provider=provider,
                model=str(state["model"] or "unknown"),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(True) if capture is not None else None,
            )

    return accumulate, finalize, on_error


def _anthropic_stream_handlers(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    request_meta: RequestMeta,
    payload: Any,
    fallback_model: str,
) -> tuple[Any, Any, Any]:
    """Accumulation + record handlers for the Anthropic raw event stream.

    message_start carries the input / cache usage plus the model; message_delta
    carries output_tokens.
    """
    state: dict[str, Any] = {
        "model": fallback_model,
        "input_tokens": 0,
        "cache_read": 0,
        "cache_write": 0,
        "output_tokens": 0,
    }
    entry_ctx = get_ambient_trace_context()
    # Prompt propagation: the prompt tag is also snapshotted at entry (so even when
    # consumed outside with_prompt / inside a different prompt, the version at entry
    # is recorded — same approach as the trace entry snapshot).
    entry_prompt = get_ambient_prompt_tag()
    # Streaming plaintext capture: the promptBody is fixed with the same entry-snapshot pattern.
    capture: _StreamCapture | None = None
    if getattr(cfg, "capture_content", False) is True:
        prompt_body = _extract_messages_prompt_body(payload) if isinstance(payload, dict) else None
        capture = _StreamCapture(prompt_body)

    def accumulate(event: Any) -> None:
        if capture is not None:
            capture.acc.push(_extract_anthropic_stream_delta_text(event))
        etype = getattr(event, "type", None)
        if etype == "message_start":
            msg = getattr(event, "message", None)
            if msg is not None:
                model = getattr(msg, "model", None)
                if model:
                    state["model"] = model
                usage = getattr(msg, "usage", None)
                if usage is not None:
                    state["input_tokens"] = int(getattr(usage, "input_tokens", 0) or 0)
                    state["cache_read"] = int(
                        getattr(usage, "cache_read_input_tokens", 0) or 0
                    )
                    state["cache_write"] = int(
                        getattr(usage, "cache_creation_input_tokens", 0) or 0
                    )
                    # message_start can also carry initial output_tokens (prevents
                    # undercounting completion tokens for short responses with no
                    # delta or on mid-stream disconnects).
                    start_out = getattr(usage, "output_tokens", None)
                    if start_out is not None:
                        state["output_tokens"] = int(start_out or 0)
        elif etype == "message_delta":
            usage = getattr(event, "usage", None)
            if usage is not None:
                out = getattr(usage, "output_tokens", None)
                if out is not None:
                    state["output_tokens"] = int(out or 0)

    def finalize(latency_ms: int, completed: bool = True) -> None:
        usage_shim = SimpleNamespace(
            input_tokens=state["input_tokens"],
            cache_read_input_tokens=state["cache_read"],
            cache_creation_input_tokens=state["cache_write"],
            output_tokens=state["output_tokens"],
        )
        shim = SimpleNamespace(model=state["model"], usage=usage_shim)
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_success_anthropic(
                recorder,
                cfg,
                shim,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(not completed) if capture is not None else None,
            )

    def on_error(exc: Exception, latency_ms: int) -> None:
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_error(
                recorder,
                cfg,
                provider="anthropic",
                model=str(state["model"] or "unknown"),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(True) if capture is not None else None,
            )

    return accumulate, finalize, on_error


def _gemini_stream_prompt_snapshot(
    cfg: ArgosvixConfig, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> str | None:
    """Entry snapshot of the promptBody for streaming plaintext capture (extracted only when capture_content=True)."""
    if getattr(cfg, "capture_content", False) is not True:
        return None
    return _extract_gemini_prompt_body(args, kwargs)


def _gemini_stream_handlers(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    request_meta: RequestMeta,
    model: str,
    prompt_body: str | None = None,
) -> tuple[Any, Any, Any]:
    """Accumulation + record handlers for Gemini streams (the final chunk's usage_metadata is cumulative)."""
    state: dict[str, Any] = {"usage": None}
    entry_ctx = get_ambient_trace_context()
    # Prompt propagation: the prompt tag is also snapshotted at entry (so even when
    # consumed outside with_prompt / inside a different prompt, the version at entry
    # is recorded — same approach as the trace entry snapshot).
    entry_prompt = get_ambient_prompt_tag()
    # Streaming plaintext capture: prompt_body receives the value the caller snapshotted at entry.
    capture: _StreamCapture | None = None
    if getattr(cfg, "capture_content", False) is True:
        capture = _StreamCapture(prompt_body)

    def accumulate(chunk: Any) -> None:
        if capture is not None:
            capture.acc.push(_extract_gemini_stream_chunk_text(chunk))
        usage = getattr(chunk, "usage_metadata", None)
        if usage is not None:
            state["usage"] = usage

    def finalize(latency_ms: int, completed: bool = True) -> None:
        shim = SimpleNamespace(usage_metadata=state["usage"])
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_success_gemini(
                recorder,
                cfg,
                shim,
                model=model,
                latency_ms=latency_ms,
                request_meta=request_meta,
                capture=capture.bodies(not completed) if capture is not None else None,
            )

    def on_error(exc: Exception, latency_ms: int) -> None:
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_error(
                recorder,
                cfg,
                provider="gemini",
                model=model,
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                capture=capture.bodies(True) if capture is not None else None,
            )

    return accumulate, finalize, on_error


## ----------------------------------------------------------------------
## Anthropic wrap (messages.create)
## ----------------------------------------------------------------------


def _wrap_anthropic(client: Any, recorder: Recorder, cfg: ArgosvixConfig) -> bool:
    messages = getattr(client, "messages", None)
    if messages is None or not hasattr(messages, "create"):
        logger.debug("argosvix wrap(anthropic): messages.create not found, skipping")
        return False

    # messages.stream() (the context manager helper) is a separate method and is not
    # recorded. create(stream=True) is recorded, but users of .stream() would
    # silently fail open, so make it explicit.
    if hasattr(messages, "stream"):
        _warn_unwrapped_stream_helper_once("anthropic", "messages.stream")

    original_create = messages.create

    if _is_async_callable(original_create):
        async def wrapped_create_async(*args: Any, **kwargs: Any) -> Any:
            kwargs = _snapshot_user_fields(kwargs)
            started = time.perf_counter()
            request_meta = _build_request_meta(kwargs)
            if kwargs.get("stream"):
                fallback_model = str(kwargs.get("model", "unknown"))
                # Note: include_usage is OpenAI-specific. Never inject it for
                # Anthropic — the request would be rejected and break the host call.
                await _gate_check_for_stream_async(
                    recorder,
                    cfg,
                    provider="anthropic",
                    model=fallback_model,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                try:
                    stream = await original_create(*args, **kwargs)
                except Exception as exc:
                    _record_error(
                        recorder,
                        cfg,
                        provider="anthropic",
                        model=fallback_model,
                        latency_ms=_ms(started),
                        exc=exc,
                        request_meta=request_meta,
                        payload=kwargs,
                    )
                    raise
                accumulate, finalize, on_error = _anthropic_stream_handlers(
                    recorder, cfg, request_meta, kwargs, fallback_model
                )
                return _AsyncRecordingStream(
                    stream,
                    accumulate=accumulate,
                    finalize=finalize,
                    on_error=on_error,
                    started=started,
                )
            try:
                await recorder.budget_gate.check_async(payload=kwargs)
                response = await original_create(*args, **kwargs)
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                _record_error(
                    recorder,
                    cfg,
                    provider="anthropic",
                    model=str(kwargs.get("model", "unknown")),
                    latency_ms=latency_ms,
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_success_anthropic(
                recorder,
                cfg,
                response,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=kwargs,
                capture=_capture_anthropic_content(cfg, kwargs, response),
            )
            return response

        messages.create = wrapped_create_async  # type: ignore[method-assign]
        return True

    def wrapped_create(*args: Any, **kwargs: Any) -> Any:
        kwargs = _snapshot_user_fields(kwargs)
        started = time.perf_counter()
        request_meta = _build_request_meta(kwargs)
        if kwargs.get("stream"):
            fallback_model = str(kwargs.get("model", "unknown"))
            _gate_check_for_stream(
                recorder,
                cfg,
                provider="anthropic",
                model=fallback_model,
                request_meta=request_meta,
                payload=kwargs,
            )
            try:
                stream = original_create(*args, **kwargs)
            except Exception as exc:
                _record_error(
                    recorder,
                    cfg,
                    provider="anthropic",
                    model=fallback_model,
                    latency_ms=_ms(started),
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            accumulate, finalize, on_error = _anthropic_stream_handlers(
                recorder, cfg, request_meta, kwargs, fallback_model
            )
            return _RecordingStream(
                stream, accumulate=accumulate, finalize=finalize, on_error=on_error, started=started
            )
        try:
            recorder.budget_gate.check(payload=kwargs)
            response = original_create(*args, **kwargs)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_error(
                recorder,
                cfg,
                provider="anthropic",
                model=str(kwargs.get("model", "unknown")),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=kwargs,
            )
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        _record_success_anthropic(
            recorder,
            cfg,
            response,
            latency_ms=latency_ms,
            request_meta=request_meta,
            payload=kwargs,
            capture=_capture_anthropic_content(cfg, kwargs, response),
        )
        return response

    messages.create = wrapped_create  # type: ignore[method-assign]
    return True


@_best_effort
def _record_success_anthropic(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    response: Any,
    *,
    latency_ms: int,
    request_meta: RequestMeta,
    payload: Any = None,
    capture: dict[str, str] | None = None,
) -> None:
    """Extract tokens + model from Anthropic Message response and record.

    Anthropic usage shape: response.usage.input_tokens + output_tokens (no total).
    """
    model = getattr(response, "model", None) or "unknown"
    usage = getattr(response, "usage", None)
    # Prompt caching: Anthropic does not include cached tokens in input_tokens
    # (they are separate fields). promptTokens follows provider convention as total
    # input (input + cache_read + cache_creation).
    cache_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    cache_write = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
    prompt_tokens = input_tokens + cache_read + cache_write
    completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    total_tokens = prompt_tokens + completion_tokens
    cost, cache_savings = calculate_cost_with_cache(
        "anthropic", model, prompt_tokens, completion_tokens, cache_read, cache_write
    )

    record = LlmCallRecord(
        id=generate_id(),
        provider="anthropic",
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cost_usd=cost,
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, "anthropic", payload),
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        cached_read_tokens=cache_read or None,
        cached_write_tokens=cache_write or None,
        cache_savings_usd=cache_savings or None,
        **(capture or {}),
    )
    recorder.record(record)


## ----------------------------------------------------------------------
## Gemini wrap (google-genai client.models.generate_content)
## ----------------------------------------------------------------------


def _wrap_gemini(client: Any, recorder: Recorder, cfg: ArgosvixConfig) -> bool:
    """Wrap the google-genai Client (the newer SDK), sync + async.

    google-genai has two families: client.models (sync) and client.aio.models
    (async). When both exist, both are wrapped (covering sync + async use cases at
    once). GenerativeModel.generate_content from the legacy google-generativeai SDK
    is also detected.
    """
    wrapped_any = False
    # Sync wrap: client.models.generate_content (+ generate_content_stream, the main streaming path).
    models = getattr(client, "models", None)
    if models is not None:
        if hasattr(models, "generate_content") and _wrap_gemini_method(models, recorder, cfg):
            wrapped_any = True
        if _wrap_gemini_stream_method(models, recorder, cfg):
            wrapped_any = True
    elif hasattr(client, "generate_content"):
        # Legacy GenerativeModel (google-generativeai) shape. The model name is read
        # from the instance's model_name attribute (args[0] is contents — the prompt
        # body — so it is never used as the model).
        legacy_hint = getattr(client, "model_name", None)
        hint = legacy_hint if isinstance(legacy_hint, str) else None
        if _wrap_gemini_method(client, recorder, cfg, model_hint=hint):
            wrapped_any = True
        if _wrap_gemini_stream_method(client, recorder, cfg, model_hint=hint):
            wrapped_any = True

    # Async wrap: client.aio.models.generate_content (the google-genai async API).
    aio = getattr(client, "aio", None)
    aio_models = getattr(aio, "models", None) if aio is not None else None
    if aio_models is not None:
        if hasattr(aio_models, "generate_content") and _wrap_gemini_method(
            aio_models, recorder, cfg
        ):
            wrapped_any = True
        if _wrap_gemini_stream_method(aio_models, recorder, cfg):
            wrapped_any = True

    if not wrapped_any:
        logger.debug("argosvix wrap(gemini): generate_content not found, skipping")
        return False
    return True


def _wrap_gemini_stream_method(
    owner: Any,
    recorder: Recorder,
    cfg: ArgosvixConfig,
    model_hint: str | None = None,
) -> bool:
    """Wrap generate_content_stream (the main streaming path in the new google-genai; always streams).

    Whether the return value is a sync or async iterator varies across SDK
    implementations, so the proxy is chosen adaptively by checking __aiter__ on the
    returned object (a coroutine function is awaited before checking).
    """
    if not hasattr(owner, "generate_content_stream"):
        return False
    original = owner.generate_content_stream

    def _resolve_model(kwargs: dict[str, Any]) -> str | None:
        m = kwargs.get("model")
        if isinstance(m, str) and m:
            return m
        return model_hint

    def _wrap_result(
        stream: Any,
        started: float,
        request_meta: RequestMeta,
        model_name: str,
        prompt_body: str | None = None,
    ) -> Any:
        # An unexpectedly awaitable return (a coroutine) cannot be wrapped (no await
        # in a sync context). Pass it through rather than break — the record is
        # missed but the call survives. Does not occur with normal SDK shapes.
        if inspect.isawaitable(stream):
            return stream
        accumulate, finalize, on_error = _gemini_stream_handlers(
            recorder, cfg, request_meta, str(model_name), prompt_body=prompt_body
        )
        if hasattr(stream, "__aiter__") and not hasattr(stream, "__iter__"):
            return _AsyncRecordingStream(
                stream, accumulate=accumulate, finalize=finalize, on_error=on_error, started=started
            )
        return _RecordingStream(
            stream, accumulate=accumulate, finalize=finalize, on_error=on_error, started=started
        )

    if _is_async_callable(original):
        async def wrapped_stream_async(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            request_meta = _build_request_meta_gemini(args, kwargs)
            model_name = _resolve_model(kwargs) or "unknown"
            await _gate_check_for_stream_async(
                recorder,
                cfg,
                provider="gemini",
                model=model_name,
                request_meta=request_meta,
                payload={"args": list(args), "kwargs": kwargs},
            )
            try:
                stream = await original(*args, **kwargs)
            except Exception as exc:
                _record_error(
                    recorder,
                    cfg,
                    provider="gemini",
                    model=model_name,
                    latency_ms=_ms(started),
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            return _wrap_result(
                stream,
                started,
                request_meta,
                model_name,
                prompt_body=_gemini_stream_prompt_snapshot(cfg, args, kwargs),
            )

        owner.generate_content_stream = wrapped_stream_async  # type: ignore[method-assign]
        return True

    def wrapped_stream(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        request_meta = _build_request_meta_gemini(args, kwargs)
        model_name = _resolve_model(kwargs) or "unknown"
        _gate_check_for_stream(
            recorder,
            cfg,
            provider="gemini",
            model=model_name,
            request_meta=request_meta,
            payload={"args": list(args), "kwargs": kwargs},
        )
        try:
            stream = original(*args, **kwargs)
        except Exception as exc:
            _record_error(
                recorder,
                cfg,
                provider="gemini",
                model=model_name,
                latency_ms=_ms(started),
                exc=exc,
                request_meta=request_meta,
                payload=kwargs,
            )
            raise
        return _wrap_result(
            stream,
            started,
            request_meta,
            model_name,
            prompt_body=_gemini_stream_prompt_snapshot(cfg, args, kwargs),
        )

    owner.generate_content_stream = wrapped_stream  # type: ignore[method-assign]
    return True


def _wrap_gemini_method(
    owner: Any,
    recorder: Recorder,
    cfg: ArgosvixConfig,
    model_hint: str | None = None,
) -> bool:
    """Monkeypatch generate_content on a given owner (models / aio.models / legacy model).

    Model resolution order: kwargs["model"], then model_hint (the legacy
    GenerativeModel.model_name). Positional args are contents (the prompt body) and
    are never used as the model — this prevents the prompt from being evaluated
    against the allowlist as a model and leaking into error messages.
    """
    original = owner.generate_content

    def _resolve_model(kwargs: dict[str, Any]) -> str | None:
        m = kwargs.get("model")
        if isinstance(m, str) and m:
            return m
        return model_hint
    is_async = _is_async_callable(original)

    if is_async:
        async def wrapped_generate_async(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            request_meta = _build_request_meta_gemini(args, kwargs)
            if kwargs.get("stream"):
                model_name = _resolve_model(kwargs) or "unknown"
                await _gate_check_for_stream_async(
                    recorder,
                    cfg,
                    provider="gemini",
                    model=model_name,
                    request_meta=request_meta,
                    payload={"args": list(args), "kwargs": kwargs},
                )
                try:
                    stream = await original(*args, **kwargs)
                except Exception as exc:
                    _record_error(
                        recorder,
                        cfg,
                        provider="gemini",
                        model=model_name,
                        latency_ms=_ms(started),
                        exc=exc,
                        request_meta=request_meta,
                        payload=kwargs,
                    )
                    raise
                accumulate, finalize, on_error = _gemini_stream_handlers(
                    recorder,
                    cfg,
                    request_meta,
                    str(model_name),
                    prompt_body=_gemini_stream_prompt_snapshot(cfg, args, kwargs),
                )
                return _AsyncRecordingStream(
                    stream,
                    accumulate=accumulate,
                    finalize=finalize,
                    on_error=on_error,
                    started=started,
                )
            try:
                await recorder.budget_gate.check_async(
                    model=_resolve_model(kwargs),
                    payload={"args": list(args), "kwargs": kwargs},
                )
                response = await original(*args, **kwargs)
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                _record_error(
                    recorder,
                    cfg,
                    provider="gemini",
                    model=_resolve_model(kwargs) or "unknown",
                    latency_ms=latency_ms,
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            model_name = _resolve_model(kwargs) or "unknown"
            _record_success_gemini(
                recorder,
                cfg,
                response,
                model=str(model_name),
                latency_ms=latency_ms,
                request_meta=request_meta,
                capture=_capture_gemini_content(cfg, args, kwargs, response),
            )
            return response

        owner.generate_content = wrapped_generate_async  # type: ignore[method-assign]
        return True

    def wrapped_generate(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        request_meta = _build_request_meta_gemini(args, kwargs)
        # In the new google-genai SDK the stream variant is a separate method,
        # generate_content_stream. Here we record the legacy GenerativeModel's
        # generate_content(stream=True) path through the transparent proxy.
        if kwargs.get("stream"):
            model_name = _resolve_model(kwargs) or "unknown"
            _gate_check_for_stream(
                recorder,
                cfg,
                provider="gemini",
                model=model_name,
                request_meta=request_meta,
                payload={"args": list(args), "kwargs": kwargs},
            )
            try:
                stream = original(*args, **kwargs)
            except Exception as exc:
                _record_error(
                    recorder,
                    cfg,
                    provider="gemini",
                    model=model_name,
                    latency_ms=_ms(started),
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            accumulate, finalize, on_error = _gemini_stream_handlers(
                recorder,
                cfg,
                request_meta,
                str(model_name),
                prompt_body=_gemini_stream_prompt_snapshot(cfg, args, kwargs),
            )
            return _RecordingStream(
                stream, accumulate=accumulate, finalize=finalize, on_error=on_error, started=started
            )
        try:
            recorder.budget_gate.check(
                model=_resolve_model(kwargs),
                payload={"args": list(args), "kwargs": kwargs},
            )
            response = original(*args, **kwargs)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_error(
                recorder,
                cfg,
                provider="gemini",
                model=_resolve_model(kwargs) or "unknown",
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=kwargs,
            )
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        model_name = _resolve_model(kwargs) or "unknown"
        _record_success_gemini(
            recorder,
            cfg,
            response,
            model=str(model_name),
            latency_ms=latency_ms,
            request_meta=request_meta,
            capture=_capture_gemini_content(cfg, args, kwargs, response),
        )
        return response

    owner.generate_content = wrapped_generate  # type: ignore[method-assign]
    return True


def _build_request_meta_gemini(args: tuple[Any, ...], kwargs: dict[str, Any]) -> RequestMeta:
    contents = kwargs.get("contents")
    messages_count = (
        len(contents) if isinstance(contents, list) else 1 if contents is not None else None
    )
    # generation_config is merged into the config kwarg in google-genai.
    config = kwargs.get("config")
    temperature: float | None = None
    max_tokens: int | None = None
    if config is not None:
        temperature = getattr(config, "temperature", None)
        max_tokens = getattr(config, "max_output_tokens", None) or getattr(
            config, "max_tokens", None
        )
    return RequestMeta(
        messages_count=messages_count,
        temperature=temperature,
        max_tokens=max_tokens,
    )


@_best_effort
def _record_success_gemini(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    response: Any,
    *,
    model: str,
    latency_ms: int,
    request_meta: RequestMeta,
    payload: Any = None,
    capture: dict[str, str] | None = None,
) -> None:
    """Extract tokens from Gemini GenerateContentResponse.

    google-genai: response.usage_metadata.prompt_token_count / candidates_token_count.
    """
    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    total_tokens = int(
        getattr(usage, "total_token_count", prompt_tokens + completion_tokens) or 0
    )
    # Prompt caching: Gemini includes cached tokens within prompt_token_count (a subset).
    cached_read = int(getattr(usage, "cached_content_token_count", 0) or 0)
    cost, cache_savings = calculate_cost_with_cache(
        "gemini", model, prompt_tokens, completion_tokens, cached_read, 0
    )

    record = LlmCallRecord(
        id=generate_id(),
        provider="gemini",
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cost_usd=cost,
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, "gemini", payload),
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        cached_read_tokens=cached_read or None,
        cache_savings_usd=cache_savings or None,
        **(capture or {}),
    )
    recorder.record(record)


## ----------------------------------------------------------------------
## Mistral wrap (mistralai chat.complete)
## ----------------------------------------------------------------------


def _wrap_mistral(client: Any, recorder: Recorder, cfg: ArgosvixConfig) -> bool:
    """Wrap the mistralai client: chat.complete (sync) + chat.complete_async (async).

    mistralai 1.x has both methods on the same client object (rather than a separate
    AsyncMistral class). When both are detected via hasattr, both are wrapped.
    """
    chat = getattr(client, "chat", None)
    if chat is None:
        logger.debug("argosvix wrap(mistral): chat not found, skipping")
        return False
    wrapped_any = False
    if hasattr(chat, "complete"):
        if _wrap_mistral_method(chat, "complete", recorder, cfg):
            wrapped_any = True
    if hasattr(chat, "complete_async"):
        if _wrap_mistral_method(chat, "complete_async", recorder, cfg):
            wrapped_any = True
    # chat.stream / stream_async (Mistral's main streaming path) are also recorded
    # via the proxy wrap. EventStream is a context manager + iterator, and
    # _RecordingStream delegates __enter__/__exit__, so it wraps as-is. Usage comes
    # on the final event; an early close is recorded once as truncated with 0 tokens.
    if hasattr(chat, "stream") and _wrap_mistral_stream_method(chat, "stream", recorder, cfg):
        wrapped_any = True
    if hasattr(chat, "stream_async") and _wrap_mistral_stream_method(
        chat, "stream_async", recorder, cfg
    ):
        wrapped_any = True
    if not wrapped_any:
        logger.debug("argosvix wrap(mistral): chat.complete[_async] not found, skipping")
    return wrapped_any


def _wrap_mistral_stream_method(
    chat: Any, attr: str, recorder: Recorder, cfg: ArgosvixConfig
) -> bool:
    """Wrap chat.stream (sync) / chat.stream_async (async) in the recording proxy."""
    original = getattr(chat, attr)
    is_async = _is_async_callable(original)

    if is_async:

        async def wrapped_stream_async(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            request_meta = _build_request_meta(kwargs)
            fallback_model = str(kwargs.get("model", "unknown"))
            await _gate_check_for_stream_async(
                recorder,
                cfg,
                provider="mistral",
                model=fallback_model,
                request_meta=request_meta,
                payload=kwargs,
            )
            stream = await original(*args, **kwargs)
            accumulate, finalize, on_error = _mistral_stream_handlers(
                recorder, cfg, request_meta, kwargs, fallback_model, started=started
            )
            return _AsyncRecordingStream(
                stream,
                accumulate=accumulate,
                finalize=finalize,
                on_error=on_error,
                started=started,
            )

        setattr(chat, attr, wrapped_stream_async)
        return True

    def wrapped_stream(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        request_meta = _build_request_meta(kwargs)
        fallback_model = str(kwargs.get("model", "unknown"))
        _gate_check_for_stream(
            recorder,
            cfg,
            provider="mistral",
            model=fallback_model,
            request_meta=request_meta,
            payload=kwargs,
        )
        stream = original(*args, **kwargs)
        accumulate, finalize, on_error = _mistral_stream_handlers(
            recorder, cfg, request_meta, kwargs, fallback_model, started=started
        )
        return _RecordingStream(
            stream,
            accumulate=accumulate,
            finalize=finalize,
            on_error=on_error,
            started=started,
        )

    setattr(chat, attr, wrapped_stream)
    return True


def _wrap_mistral_method(
    chat: Any, attr: str, recorder: Recorder, cfg: ArgosvixConfig
) -> bool:
    original = getattr(chat, attr)
    is_async = _is_async_callable(original)

    if is_async:
        async def wrapped_async(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("stream"):
                # No longer warn+pass-through: record with the same handler as chat.stream_async.
                started = time.perf_counter()
                request_meta = _build_request_meta(kwargs)
                fallback_model = str(kwargs.get("model", "unknown"))
                await _gate_check_for_stream_async(
                    recorder,
                    cfg,
                    provider="mistral",
                    model=fallback_model,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                stream = await original(*args, **kwargs)
                # Wrap only when the return value is an iterable / context manager
                # (complete's stream kwarg behaves inconsistently across SDK
                # versions; when the shape differs, warn+pass-through as before —
                # compatibility first).
                if not _looks_like_stream(stream, aio=True):
                    _warn_stream_unsupported_once("mistral")
                    return stream
                accumulate, finalize, on_error = _mistral_stream_handlers(
                    recorder, cfg, request_meta, kwargs, fallback_model, started=started
                )
                return _AsyncRecordingStream(
                    stream,
                    accumulate=accumulate,
                    finalize=finalize,
                    on_error=on_error,
                    started=started,
                )
            started = time.perf_counter()
            request_meta = _build_request_meta(kwargs)
            try:
                await recorder.budget_gate.check_async(payload=kwargs)
                response = await original(*args, **kwargs)
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                _record_error(
                    recorder,
                    cfg,
                    provider="mistral",
                    model=str(kwargs.get("model", "unknown")),
                    latency_ms=latency_ms,
                    exc=exc,
                    request_meta=request_meta,
                    payload=kwargs,
                )
                raise
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_success_mistral(
                recorder,
                cfg,
                response,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=kwargs,
                capture=_capture_chat_content(cfg, kwargs, response),
            )
            return response

        setattr(chat, attr, wrapped_async)
        return True

    def wrapped_sync(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("stream"):
            # Mistral's stream variant is the separate chat.stream method, but the
            # kwarg form is also supported: no longer warn+pass-through; record with
            # the same handler as chat.stream.
            started = time.perf_counter()
            request_meta = _build_request_meta(kwargs)
            fallback_model = str(kwargs.get("model", "unknown"))
            _gate_check_for_stream(
                recorder,
                cfg,
                provider="mistral",
                model=fallback_model,
                request_meta=request_meta,
                payload=kwargs,
            )
            stream = original(*args, **kwargs)
            # Wrap only when the return value is an iterable / context manager (compatibility first).
            if not _looks_like_stream(stream, aio=False):
                _warn_stream_unsupported_once("mistral")
                return stream
            accumulate, finalize, on_error = _mistral_stream_handlers(
                recorder, cfg, request_meta, kwargs, fallback_model, started=started
            )
            return _RecordingStream(
                stream,
                accumulate=accumulate,
                finalize=finalize,
                on_error=on_error,
                started=started,
            )
        started = time.perf_counter()
        request_meta = _build_request_meta(kwargs)
        try:
            recorder.budget_gate.check(payload=kwargs)
            response = original(*args, **kwargs)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_error(
                recorder,
                cfg,
                provider="mistral",
                model=str(kwargs.get("model", "unknown")),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=kwargs,
            )
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        _record_success_mistral(
            recorder,
            cfg,
            response,
            latency_ms=latency_ms,
            request_meta=request_meta,
            payload=kwargs,
            capture=_capture_chat_content(cfg, kwargs, response),
        )
        return response

    setattr(chat, attr, wrapped_sync)
    return True


@_best_effort
def _record_success_mistral(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    response: Any,
    *,
    latency_ms: int,
    request_meta: RequestMeta,
    payload: Any = None,
    capture: dict[str, str] | None = None,
    ttft_ms: int | None = None,
) -> None:
    """Mistral usage shape is OpenAI-compatible (prompt_tokens / completion_tokens / total_tokens).

    usage handles both dict and attribute objects (with the stream's dict fallback,
    getattr alone would read all zeros and corrupt the billing record).
    """
    model = getattr(response, "model", None) or "unknown"
    usage = getattr(response, "usage", None)

    def _u(key: str, default: int = 0) -> int:
        if usage is None:
            return default
        if isinstance(usage, dict):
            return int(usage.get(key, default) or default)
        return int(getattr(usage, key, default) or default)

    prompt_tokens = _u("prompt_tokens")
    completion_tokens = _u("completion_tokens")
    total_tokens = _u("total_tokens", prompt_tokens + completion_tokens)
    cost = calculate_cost("mistral", model, prompt_tokens, completion_tokens)

    record = LlmCallRecord(
        id=generate_id(),
        provider="mistral",
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cost_usd=cost,
        latency_ms=latency_ms,
        timestamp=now_iso(),
        tags=_build_tags(cfg, "mistral", payload),
        request_meta=request_meta,
        **_resolve_trace_fields(cfg),
        ttft_ms=ttft_ms,
        **(capture or {}),
    )
    recorder.record(record)


def _extract_mistral_stream_delta_text(event: Any) -> str | None:
    """Delta body of a Mistral CompletionEvent. The chunk payload rides on event.data (falls back to the event itself)."""
    data = getattr(event, "data", None)
    if data is None:
        data = event
    choices = getattr(data, "choices", None)
    if isinstance(data, dict):
        choices = data.get("choices")
    if not choices:
        return None
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else getattr(first, "delta", None)
    if delta is None:
        return None
    content = delta.get("content") if isinstance(delta, dict) else getattr(delta, "content", None)
    return content if isinstance(content, str) else None


def _looks_like_stream(obj: Any, *, aio: bool) -> bool:
    """Defensive check for whether the return value is stream-shaped (iterator / context manager)."""
    if aio:
        return hasattr(obj, "__aiter__") or hasattr(obj, "__aenter__")
    return hasattr(obj, "__iter__") or hasattr(obj, "__enter__")


def _mistral_stream_handlers(
    recorder: Recorder,
    cfg: ArgosvixConfig,
    request_meta: RequestMeta,
    payload: Any,
    fallback_model: str,
    started: float | None = None,
) -> tuple[Any, Any, Any]:
    """Accumulation + record handlers for the Mistral EventStream (usage on the final event, OpenAI-compatible shape)."""
    state: dict[str, Any] = {"model": fallback_model, "usage": None, "ttft_ms": None}
    entry_ctx = get_ambient_trace_context()
    entry_prompt = get_ambient_prompt_tag()
    capture: _StreamCapture | None = None
    if getattr(cfg, "capture_content", False) is True:
        prompt_body = _extract_messages_prompt_body(payload) if isinstance(payload, dict) else None
        capture = _StreamCapture(prompt_body)

    def accumulate(event: Any) -> None:
        data = getattr(event, "data", None)
        if data is None:  # a falsy real object (e.g. {}) must not fall back to the event
            data = event
        model = data.get("model") if isinstance(data, dict) else getattr(data, "model", None)
        if model:
            state["model"] = model
        text = _extract_mistral_stream_delta_text(event)
        if state["ttft_ms"] is None and started is not None and text:
            state["ttft_ms"] = int((time.perf_counter() - started) * 1000)
        if capture is not None:
            capture.acc.push(text)
        usage = data.get("usage") if isinstance(data, dict) else getattr(data, "usage", None)
        if usage is not None:
            state["usage"] = usage

    def finalize(latency_ms: int, completed: bool = True) -> None:
        shim = SimpleNamespace(model=state["model"], usage=state["usage"])
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_success_mistral(
                recorder,
                cfg,
                shim,
                latency_ms=latency_ms,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(not completed) if capture is not None else None,
                ttft_ms=state["ttft_ms"],
            )

    def on_error(exc: Exception, latency_ms: int) -> None:
        with pin_context(entry_ctx, prompt_tag=entry_prompt):
            _record_error(
                recorder,
                cfg,
                provider="mistral",
                model=str(state["model"] or "unknown"),
                latency_ms=latency_ms,
                exc=exc,
                request_meta=request_meta,
                payload=payload,
                capture=capture.bodies(True) if capture is not None else None,
            )

    return accumulate, finalize, on_error


def _extract_error_details(exc: Exception) -> ErrorDetails | None:
    """Best-effort extraction of the OpenAI APIError shape (status_code / code / type / param)."""
    status_code = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    type_ = getattr(exc, "type", None)
    param = getattr(exc, "param", None)

    # Some providers wrap details in a `.response` attribute (an httpx Response).
    response = getattr(exc, "response", None)
    retry_after_header: int | None = None
    if response is not None:
        headers = getattr(response, "headers", None)
        if headers is not None:
            try:
                val = headers.get("retry-after")
                if val is not None:
                    retry_after_header = int(float(val))
            except (TypeError, ValueError):
                retry_after_header = None

    if not any([status_code, code, type_, param, retry_after_header]):
        return None
    return ErrorDetails(
        status_code=int(status_code) if isinstance(status_code, (int, float)) else None,
        code=str(code) if code is not None else None,
        type=str(type_) if type_ is not None else None,
        param=str(param) if param is not None else None,
        retry_after=retry_after_header,
    )
