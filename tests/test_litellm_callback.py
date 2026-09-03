"""ArgosvixLogger (LiteLLM callback) tests.

litellm itself is an optional dependency, so these tests inject a minimal stub
module before importing argosvix.litellm_callback (when the real litellm is
installed, the stub is skipped and the real CustomLogger is used).
"""

from __future__ import annotations

import asyncio
import sys
import types
from datetime import datetime, timedelta
from typing import Any

# -- litellm stub (only when not installed) ---------------------------------
if "litellm" not in sys.modules:
    try:
        import litellm  # noqa: F401
    except ImportError:
        _litellm = types.ModuleType("litellm")
        _integrations = types.ModuleType("litellm.integrations")
        _custom_logger = types.ModuleType("litellm.integrations.custom_logger")

        class _StubCustomLogger:
            def __init__(self, **kwargs: Any) -> None:
                pass

        _custom_logger.CustomLogger = _StubCustomLogger
        _integrations.custom_logger = _custom_logger
        _litellm.integrations = _integrations
        sys.modules["litellm"] = _litellm
        sys.modules["litellm.integrations"] = _integrations
        sys.modules["litellm.integrations.custom_logger"] = _custom_logger

from argosvix.litellm_callback import _PROVIDER_MAP, ArgosvixLogger, _warned_providers
from argosvix.types import ArgosvixConfig

START = datetime(2026, 7, 11, 12, 0, 0)
END = START + timedelta(milliseconds=234)


def make_logger() -> ArgosvixLogger:
    # flush_interval_ms=60_000 keeps the background flush timer beyond the test
    # duration so no real ingest POST is attempted (repo-wide test convention).
    return ArgosvixLogger(ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000))


def success_kwargs(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "model": "gpt-4o",
        "litellm_params": {"custom_llm_provider": "openai"},
        "response_cost": 0.00123,
    }
    base.update(overrides)
    return base


def response_dict(
    model: str = "gpt-4o", prompt: int = 42, completion: int = 18, **usage_extra: Any
) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }
    usage.update(usage_extra)
    return {"model": model, "usage": usage}


def test_success_records_tokens_and_litellm_cost() -> None:
    logger = make_logger()
    logger.log_success_event(success_kwargs(), response_dict(), START, END)
    assert len(logger._recorder._buffer) == 1
    rec = logger._recorder._buffer[0]
    assert rec.provider == "openai"
    assert rec.model == "gpt-4o"
    assert rec.prompt_tokens == 42
    assert rec.completion_tokens == 18
    assert rec.total_tokens == 60
    assert rec.cost_usd == 0.00123
    assert rec.latency_ms == 234
    assert rec.error is None
    assert rec.tags.get("integration") == "litellm"


def test_cost_falls_back_to_pricing_table() -> None:
    logger = make_logger()
    kwargs = success_kwargs(response_cost=None, model="gpt-5.5")
    logger.log_success_event(kwargs, response_dict(model="gpt-5.5"), START, END)
    rec = logger._recorder._buffer[0]
    # gpt-5.5: $5/1M input + $30/1M output
    expected = 42 * 5.0 / 1_000_000 + 18 * 30.0 / 1_000_000
    assert abs(rec.cost_usd - expected) < 1e-12


def test_provider_prefix_model_maps_xai_to_real_provider() -> None:
    logger = make_logger()
    kwargs = success_kwargs(model="xai/grok-4.5", litellm_params={})
    logger.log_success_event(kwargs, response_dict(model="grok-4.5"), START, END)
    rec = logger._recorder._buffer[0]
    assert rec.provider == "xai"  # 2026-07-17 実プロバイダー化
    assert rec.model == "grok-4.5"


def test_provider_prefix_model_maps_deepseek_to_real_provider() -> None:
    # 2026-07-26: DeepSeek だけ写像から抜けていて、呼び出しが記録されず警告だけ出ていた。
    # 識別子 "deepseek" は litellm/constants.py の一覧で確認(名前からの推測ではない)。
    logger = make_logger()
    kwargs = success_kwargs(model="deepseek/deepseek-v4-flash", litellm_params={})
    logger.log_success_event(kwargs, response_dict(model="deepseek-v4-flash"), START, END)
    rec = logger._recorder._buffer[0]
    assert rec.provider == "deepseek"
    assert rec.model == "deepseek-v4-flash"
    # 単価表に載っているので、コストが 0 に落ちない
    assert rec.cost_usd > 0


def test_provider_prefix_model_maps_dashscope_to_alibaba() -> None:
    # 2026-08-05: Qwen 対応。識別子 "dashscope" は docs.litellm.ai/docs/providers/dashscope
    # で確認(名前からの推測ではない)。"dashscope/qwen3.8-max" の形で届く。
    logger = make_logger()
    kwargs = success_kwargs(model="dashscope/qwen3.8-max", litellm_params={})
    logger.log_success_event(kwargs, response_dict(model="qwen3.8-max"), START, END)
    rec = logger._recorder._buffer[0]
    assert rec.provider == "alibaba"
    assert rec.model == "qwen3.8-max"
    assert rec.cost_usd > 0


def test_provider_prefix_model_maps_meta_to_meta() -> None:
    # 2026-09-03: Meta Model API 対応。識別子 "meta" は docs.litellm.ai/docs/providers/meta
    # で確認(名前からの推測ではない)。"meta/muse-spark-1.3" の形で届く。
    logger = make_logger()
    kwargs = success_kwargs(model="meta/muse-spark-1.3", litellm_params={})
    logger.log_success_event(kwargs, response_dict(model="muse-spark-1.3"), START, END)
    rec = logger._recorder._buffer[0]
    assert rec.provider == "meta"
    assert rec.model == "muse-spark-1.3"
    assert rec.cost_usd > 0


def test_unmapped_provider_skips_and_warns_once(capsys: Any) -> None:
    _warned_providers.clear()
    logger = make_logger()
    kwargs = success_kwargs(litellm_params={"custom_llm_provider": "cohere"})
    logger.log_success_event(kwargs, response_dict(), START, END)
    logger.log_success_event(kwargs, response_dict(), START, END)
    assert len(logger._recorder._buffer) == 0
    err = capsys.readouterr().err
    assert err.count("cohere") == 1


def test_failure_records_error() -> None:
    logger = make_logger()
    kwargs = success_kwargs(exception=RuntimeError("boom"), response_cost=None)
    logger.log_failure_event(kwargs, None, START, END)
    rec = logger._recorder._buffer[0]
    assert rec.error == "boom"
    assert rec.total_tokens == 0
    assert rec.cost_usd == 0.0
    assert rec.latency_ms == 234


def test_cache_hit_records_zero_cost() -> None:
    # LiteLLM cache hit: cache_hit=True + response_cost=0.0 — no provider spend,
    # so the pricing-table fallback must NOT kick in (Codex review major 1).
    logger = make_logger()
    kwargs = success_kwargs(cache_hit=True, response_cost=0.0, model="gpt-5.5")
    logger.log_success_event(kwargs, response_dict(model="gpt-5.5"), START, END)
    rec = logger._recorder._buffer[0]
    assert rec.cost_usd == 0.0


def test_failed_stream_keeps_partial_usage_and_cost() -> None:
    # A stream that dies mid-flight still billed the emitted tokens — the
    # failure record must carry the partial usage (Codex review major 2).
    logger = make_logger()
    kwargs = success_kwargs(
        exception=RuntimeError("connection reset"),
        response_cost=0.00042,
        complete_streaming_response=response_dict(prompt=100, completion=7),
    )
    logger.log_failure_event(kwargs, None, START, END)
    rec = logger._recorder._buffer[0]
    assert rec.error == "connection reset"
    assert rec.prompt_tokens == 100
    assert rec.completion_tokens == 7
    assert rec.cost_usd == 0.00042


def test_streaming_uses_complete_streaming_response() -> None:
    logger = make_logger()
    kwargs = success_kwargs(complete_streaming_response=response_dict(prompt=10, completion=5))
    logger.log_success_event(kwargs, None, START, END)
    rec = logger._recorder._buffer[0]
    assert rec.prompt_tokens == 10
    assert rec.completion_tokens == 5


def test_cached_tokens_extracted_from_details() -> None:
    logger = make_logger()
    resp = response_dict(prompt_tokens_details={"cached_tokens": 30})
    logger.log_success_event(success_kwargs(), resp, START, END)
    rec = logger._recorder._buffer[0]
    assert rec.cached_read_tokens == 30


def test_async_handlers_record() -> None:
    logger = make_logger()

    async def run() -> None:
        await logger.async_log_success_event(success_kwargs(), response_dict(), START, END)
        await logger.async_log_failure_event(
            success_kwargs(exception=ValueError("x")), None, START, END
        )

    asyncio.run(run())
    assert len(logger._recorder._buffer) == 2


def test_recording_never_raises_on_garbage_event() -> None:
    logger = make_logger()
    # best-effort: completely malformed payloads must not raise
    logger.log_success_event(None, None, None, None)
    logger.log_failure_event({"litellm_params": {"custom_llm_provider": "openai"}}, None, "x", "y")


def test_provider_map_values_are_all_declared_in_the_provider_type() -> None:
    """写像の値が公開型に載っていること。

    ⚠ Literal は実行時に効かないので、型と実装がずれても普通のテストは通る。
    docs が対応と書くのに型が拒否する状態を、ここで機械的に止める。
    """
    from typing import get_args

    from argosvix.types import Provider

    declared = set(get_args(Provider))
    used = set(_PROVIDER_MAP.values())
    assert used <= declared, f"型に無い値: {sorted(used - declared)}"
    assert "deepseek" in declared
