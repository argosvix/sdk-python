"""Defense gate for automatic trace context propagation (Python).

Verifies that multiple wrapped LLM calls inside with_trace are automatically
grouped into the same trace without explicit trace_ids, each with its own span_id.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from argosvix.context import _reset_observation_sinks


@pytest.fixture(autouse=True)
def _reset_sinks() -> None:
    # The observation sink registry accumulates at module level, so reset it
    # between tests (production assumes one wrap per process).
    _reset_observation_sinks()

from argosvix import (
    ArgosvixConfig,
    get_ambient_trace_context,
    get_recorder,
    observe,
    with_span,
    with_trace,
    wrap,
)

_CFG = dict(api_key="argosvix_live_test", flush_interval_ms=60_000)


class _Usage:
    def __init__(self) -> None:
        self.prompt_tokens = 10
        self.completion_tokens = 5
        self.total_tokens = 15


class _Resp:
    def __init__(self) -> None:
        self.model = "gpt-5.5"
        self.usage = _Usage()


class _Completions:
    def create(self, **kwargs: Any) -> _Resp:
        return _Resp()


class OpenAI:
    def __init__(self) -> None:
        self.chat = type("C", (), {"completions": _Completions()})()


def test_with_trace_groups_calls() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_trace():
        client.chat.completions.create(model="gpt-5.5", messages=[{"role": "user", "content": "a"}])
        client.chat.completions.create(model="gpt-5.5", messages=[{"role": "user", "content": "b"}])
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 2
    # Same trace.
    assert rec._buffer[0].trace_id is not None
    assert rec._buffer[0].trace_id == rec._buffer[1].trace_id
    # Each has its own span (separate nodes).
    assert rec._buffer[0].span_id and rec._buffer[1].span_id
    assert rec._buffer[0].span_id != rec._buffer[1].span_id
    # Directly under the trace = no parent.
    assert rec._buffer[0].parent_span_id is None


def test_explicit_trace_id() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_trace("trace_x"):
        client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].trace_id == "trace_x"


def test_standalone_has_no_trace() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].trace_id is None
    assert rec._buffer[0].span_id is None


def test_config_trace_id_wins_over_ambient() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(trace_id="cfg_trace", **_CFG))
    with with_trace("ambient_trace"):
        client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].trace_id == "cfg_trace"


def test_auto_context_false_ignores_ambient() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(auto_context=False, **_CFG))
    with with_trace("ambient_trace"):
        client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].trace_id is None


def test_contextvars_follow_async() -> None:
    """contextvars follows across awaits (calls group into the same trace even in async code)."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    async def run() -> None:
        with with_trace():
            client.chat.completions.create(model="gpt-5.5", messages=[])
            await asyncio.sleep(0)
            client.chat.completions.create(model="gpt-5.5", messages=[])

    asyncio.run(run())
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 2
    assert rec._buffer[0].trace_id == rec._buffer[1].trace_id


def test_ambient_only_inside_with_trace() -> None:
    assert get_ambient_trace_context() is None
    with with_trace() as tid:
        ctx = get_ambient_trace_context()
        assert ctx is not None and ctx.trace_id == tid
    assert get_ambient_trace_context() is None


class _StreamUsage:
    def __init__(self) -> None:
        self.prompt_tokens = 10
        self.completion_tokens = 5
        self.total_tokens = 15
        self.prompt_tokens_details = None


class _StreamChunk:
    def __init__(self, usage: Any = None) -> None:
        self.model = "gpt-5.5"
        self.usage = usage


def _streaming_client() -> OpenAI:
    client = OpenAI()
    client.chat.completions.create = lambda **kw: iter(  # type: ignore[attr-defined]
        [_StreamChunk(), _StreamChunk(_StreamUsage())]
    )
    return client


def test_stream_created_in_trace_consumed_outside_keeps_trace() -> None:
    """A stream created inside with_trace but consumed outside still records the
    trace from the entry point (the entry snapshot prevents ambient loss/mix-ups at
    finalize time)."""
    client = _streaming_client()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_trace("t_entry"):
        stream = client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
    # Consumed after leaving with_trace (ambient is already None).
    assert get_ambient_trace_context() is None
    list(stream)
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].trace_id == "t_entry"


def test_with_span_emits_observation_and_nests_generation() -> None:
    """with_span emits an observation, and generations underneath nest as children."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_trace():
        with with_span("retrieval", "retrieve_docs", metadata={"docCount": 3}):
            client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    obs = rec._obs_buffer[0]
    assert obs.type == "retrieval"
    assert obs.name == "retrieve_docs"
    assert obs.status == "ok"
    # The generation is a child of the span (parent_span_id == span_id), same trace.
    assert len(rec._buffer) == 1
    assert rec._buffer[0].parent_span_id == obs.span_id
    assert rec._buffer[0].trace_id == obs.trace_id


def test_with_span_error_status() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    raised = False
    try:
        with with_trace():
            with with_span("tool", "do_thing"):
                raise ValueError("tool failed")
    except ValueError:
        raised = True
    assert raised
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    assert rec._obs_buffer[0].status == "error"
    assert "tool failed" in (rec._obs_buffer[0].error or "")


def test_concurrent_traces_isolated() -> None:
    """Records do not mix when two with_trace blocks run concurrently via asyncio.gather."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    async def one(tid: str) -> None:
        with with_trace(tid):
            client.chat.completions.create(model="gpt-5.5", messages=[])
            await asyncio.sleep(0)
            client.chat.completions.create(model="gpt-5.5", messages=[])

    async def run() -> None:
        await asyncio.gather(one("traceA"), one("traceB"))

    asyncio.run(run())
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 4
    by_trace: dict[str, int] = {}
    for r in rec._buffer:
        by_trace[r.trace_id] = by_trace.get(r.trace_id, 0) + 1
    # Exactly 2 records per trace, no crosstalk.
    assert by_trace == {"traceA": 2, "traceB": 2}


def test_observe_decorator_sync() -> None:
    """@observe (with arguments) instruments a sync function as a span; the return value passes through and children nest."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    @observe(type="retrieval", name="retrieve_docs")
    def retrieve(q: str) -> str:
        client.chat.completions.create(model="gpt-5.5", messages=[])
        return f"docs for {q}"

    with with_trace():
        result = retrieve("hello")
    assert result == "docs for hello"
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    assert rec._obs_buffer[0].type == "retrieval"
    assert rec._obs_buffer[0].name == "retrieve_docs"
    assert rec._obs_buffer[0].status == "ok"
    assert rec._buffer[0].parent_span_id == rec._obs_buffer[0].span_id


def test_observe_bare_uses_func_name_and_default_type() -> None:
    """Bare @observe uses the function name as name and the default type=span."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    @observe
    def my_step() -> int:
        return 42

    with with_trace():
        assert my_step() == 42
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    assert rec._obs_buffer[0].name == "my_step"
    assert rec._obs_buffer[0].type == "span"


def test_observe_error_status_and_reraise() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    @observe(type="tool")
    def boom() -> None:
        raise ValueError("kaboom")

    raised = False
    try:
        with with_trace():
            boom()
    except ValueError:
        raised = True
    assert raised
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    assert rec._obs_buffer[0].status == "error"
    assert "kaboom" in (rec._obs_buffer[0].error or "")


def test_observe_async() -> None:
    """@observe also instruments async functions (the span lasts until the await completes)."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    @observe(type="agent", name="agent_step")
    async def step(x: int) -> int:
        await asyncio.sleep(0)
        return x * 2

    async def run() -> int:
        with with_trace():
            return await step(21)

    result = asyncio.run(run())
    assert result == 42
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._obs_buffer) == 1
    assert rec._obs_buffer[0].name == "agent_step"
    assert rec._obs_buffer[0].type == "agent"
    assert rec._obs_buffer[0].status == "ok"
