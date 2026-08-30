"""Tests for streaming recording (parity with the TS SDK).

Verifies, with per-provider fake streams, that the stream=True return value is
wrapped in a transparent proxy and usage is recorded on completion. Real SDK
integration is covered separately (manual/CI).
"""

from __future__ import annotations

import asyncio
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap

_CFG = dict(api_key="argosvix_live_test", flush_interval_ms=60_000)


# --- OpenAI sync streaming -------------------------------------------------


class _OAUsageDetails:
    def __init__(self, cached: int) -> None:
        self.cached_tokens = cached


class _OAUsage:
    def __init__(self, prompt: int, completion: int, cached: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion
        self.prompt_tokens_details = _OAUsageDetails(cached)


class _OAChunk:
    def __init__(self, model: str, usage: Any = None) -> None:
        self.model = model
        self.usage = usage


class _OAStreamCompletions:
    def __init__(self) -> None:
        self.last_call: dict[str, Any] | None = None

    def create(self, **kwargs: Any) -> Any:
        self.last_call = kwargs
        # Usage rides only on the final chunk (OpenAI behavior with include_usage set).
        return iter(
            [
                _OAChunk("gpt-5.5"),
                _OAChunk("gpt-5.5"),
                _OAChunk("gpt-5.5", _OAUsage(prompt=1000, completion=200, cached=800)),
            ]
        )


class _OAChat:
    def __init__(self) -> None:
        self.completions = _OAStreamCompletions()


class OpenAI:
    def __init__(self) -> None:
        self.chat = _OAChat()


def test_openai_sync_stream_records_after_consumption() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    rec = get_recorder(client)
    assert rec is not None
    # Nothing is recorded before consumption (the stream is lazy).
    assert len(rec._buffer) == 0
    chunks = list(stream)
    # Since we injected include_usage, the usage-only chunk (usage present / choices
    # empty) that OpenAI appends is not passed to the host. The consumer sees only
    # the 2 content chunks (the usage is still reflected in the record).
    assert len(chunks) == 2
    # One record is written after consumption.
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "openai"
    assert record.model == "gpt-5.5"
    assert record.prompt_tokens == 1000
    assert record.completion_tokens == 200
    assert record.cached_read_tokens == 800
    # gpt-5.5 input $5/1M, cached input $0.50/1M (official, verified 2026-07-12).
    # Uncached 200*$5/1M + cached 800*$0.5/1M + output 200*$30/1M
    # = 0.001 + 0.0004 + 0.006 = 0.0074
    assert abs(record.cost_usd - 0.0074) < 1e-6
    # Savings = 800*($5-$0.5)/1M = 0.0036
    assert abs((record.cache_savings_usd or 0) - 0.0036) < 1e-6


def test_openai_stream_without_usage_records_zero() -> None:
    """Even without include_usage (no usage), record with 0 tokens for count/latency."""
    client = OpenAI()
    # Swap in a stream with no usage.
    client.chat.completions.create = lambda **kw: iter(  # type: ignore[method-assign]
        [_OAChunk("gpt-5.5"), _OAChunk("gpt-5.5")]
    )
    wrap(client, ArgosvixConfig(**_CFG))
    list(client.chat.completions.create(model="gpt-5.5", messages=[], stream=True))
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].prompt_tokens == 0
    assert rec._buffer[0].cost_usd == 0.0


def test_openai_stream_error_records_error() -> None:
    client = OpenAI()

    def _boom(**kw: Any) -> Any:
        def gen() -> Any:
            yield _OAChunk("gpt-5.5")
            raise RuntimeError("mid-stream boom")

        return gen()

    client.chat.completions.create = _boom  # type: ignore[method-assign]
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
    rec = get_recorder(client)
    assert rec is not None
    raised = False
    try:
        list(stream)
    except RuntimeError:
        raised = True
    assert raised
    assert len(rec._buffer) == 1
    assert rec._buffer[0].error is not None
    assert "boom" in rec._buffer[0].error


# --- OpenAI async streaming ------------------------------------------------


class _AsyncOAStream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    def __aiter__(self) -> Any:
        async def gen() -> Any:
            for c in self._chunks:
                yield c

        return gen()


class _AsyncOACompletions:
    async def create(self, **kwargs: Any) -> Any:
        return _AsyncOAStream(
            [
                _OAChunk("gpt-5.5"),
                _OAChunk("gpt-5.5", _OAUsage(prompt=500, completion=100, cached=0)),
            ]
        )


class _AsyncOAChat:
    def __init__(self) -> None:
        self.completions = _AsyncOACompletions()


class AsyncOpenAI:
    def __init__(self) -> None:
        self.chat = _AsyncOAChat()


def test_openai_async_stream_records() -> None:
    client = AsyncOpenAI()
    wrap(client, ArgosvixConfig(**_CFG))

    async def run() -> None:
        stream = await client.chat.completions.create(
            model="gpt-5.5", messages=[], stream=True
        )
        async for _chunk in stream:
            pass

    asyncio.run(run())
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].prompt_tokens == 500
    assert rec._buffer[0].completion_tokens == 100


class _CancelStream:
    def __aiter__(self) -> Any:
        async def gen() -> Any:
            yield _OAChunk("gpt-5.5", _OAUsage(prompt=300, completion=0, cached=0))
            raise asyncio.CancelledError()

        return gen()


def test_async_stream_cancel_records() -> None:
    """Records are not lost on asyncio.CancelledError (client disconnect / timeout)."""
    client = AsyncOpenAI()

    async def _create(**kwargs: Any) -> Any:
        return _CancelStream()

    client.chat.completions.create = _create  # type: ignore[method-assign]
    wrap(client, ArgosvixConfig(**_CFG))
    captured: dict[str, Any] = {}

    async def run() -> None:
        stream = await client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
        try:
            async for _chunk in stream:
                pass
        except asyncio.CancelledError:
            captured["cancelled"] = True

    asyncio.run(run())
    assert captured.get("cancelled") is True
    rec = get_recorder(client)
    assert rec is not None
    # One record is still written on cancel (consumption had started, so it is a
    # partial success reflecting the accumulated usage).
    assert len(rec._buffer) == 1
    assert rec._buffer[0].prompt_tokens == 300


def test_accumulate_error_records_as_error() -> None:
    """When accumulate (usage extraction) throws due to schema drift, record once as
    an error (prevents a false success).

    Anthropic's accumulate coerces usage to int at message_start, so break it there.
    """

    class _BadUsage:
        @property
        def input_tokens(self) -> int:
            raise ValueError("schema drift")

    client = Anthropic()
    client.messages.create = lambda **kw: iter(  # type: ignore[method-assign]
        [_AntEvent("message_start", message=_AntMessage("claude-opus-4-8", _BadUsage()))]
    )
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.messages.create(model="claude-opus-4-8", messages=[], stream=True)
    raised = False
    try:
        list(stream)
    except ValueError:
        raised = True
    assert raised
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].error is not None


# --- Anthropic sync streaming ----------------------------------------------


class _AntUsage:
    def __init__(
        self,
        input_tokens: int = 0,
        cache_read: int = 0,
        cache_write: int = 0,
        output_tokens: int = 0,
    ) -> None:
        self.input_tokens = input_tokens
        self.cache_read_input_tokens = cache_read
        self.cache_creation_input_tokens = cache_write
        self.output_tokens = output_tokens


class _AntMessage:
    def __init__(self, model: str, usage: _AntUsage) -> None:
        self.model = model
        self.usage = usage


class _AntEvent:
    def __init__(self, type_: str, message: Any = None, usage: Any = None) -> None:
        self.type = type_
        self.message = message
        self.usage = usage


class _AntMessages:
    def create(self, **kwargs: Any) -> Any:
        return iter(
            [
                _AntEvent(
                    "message_start",
                    message=_AntMessage(
                        "claude-opus-4-8",
                        _AntUsage(input_tokens=200, cache_read=800, cache_write=0),
                    ),
                ),
                _AntEvent("content_block_delta"),
                _AntEvent("message_delta", usage=_AntUsage(output_tokens=150)),
            ]
        )


class Anthropic:
    def __init__(self) -> None:
        self.messages = _AntMessages()


def test_anthropic_sync_stream_records_with_cache() -> None:
    client = Anthropic()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.messages.create(
        model="claude-opus-4-8", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    list(stream)
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "anthropic"
    assert record.model == "claude-opus-4-8"
    # promptTokens = input(200) + cache_read(800) + cache_write(0) = 1000
    assert record.prompt_tokens == 1000
    assert record.completion_tokens == 150
    assert record.cached_read_tokens == 800
    # Savings = 800/1M*5*(1-0.1) = 0.0036
    assert abs((record.cache_savings_usd or 0) - 0.0036) < 1e-6


# --- Gemini sync streaming -------------------------------------------------


class _GemUsage:
    def __init__(self, prompt: int, completion: int, cached: int = 0) -> None:
        self.prompt_token_count = prompt
        self.candidates_token_count = completion
        self.total_token_count = prompt + completion
        self.cached_content_token_count = cached


class _GemChunk:
    def __init__(self, usage: Any = None) -> None:
        self.usage_metadata = usage


class _GemModels:
    def generate_content(self, **kwargs: Any) -> Any:
        # The final chunk's usage_metadata is cumulative.
        return iter(
            [
                _GemChunk(),
                _GemChunk(_GemUsage(prompt=1000, completion=300, cached=400)),
            ]
        )


class GenAIClient:
    def __init__(self) -> None:
        self.models = _GemModels()


def test_gemini_sync_stream_records_with_cache() -> None:
    client = GenAIClient()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.models.generate_content(
        model="gemini-3-flash", contents="hi", stream=True
    )
    list(stream)
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "gemini"
    assert record.model == "gemini-3-flash"
    assert record.prompt_tokens == 1000
    assert record.completion_tokens == 300
    assert record.cached_read_tokens == 400
    # gemini-3-flash input $0.5/1M, cached at 10%. Savings = 400/1M*0.5*(1-0.1) = 0.00018
    assert abs((record.cache_savings_usd or 0) - 0.00018) < 1e-6


class _GemStreamModels:
    """The new google-genai's main streaming path: generate_content_stream (a separate method)."""

    def generate_content_stream(self, **kwargs: Any) -> Any:
        return iter([_GemChunk(), _GemChunk(_GemUsage(prompt=500, completion=100, cached=0))])


class GenAIStreamClient:
    def __init__(self) -> None:
        self.models = _GemStreamModels()


def test_gemini_generate_content_stream_helper_records() -> None:
    """The separate generate_content_stream method is also wrapped."""
    client = GenAIStreamClient()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.models.generate_content_stream(model="gemini-3-flash", contents="hi")
    list(stream)
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].provider == "gemini"
    assert rec._buffer[0].prompt_tokens == 500


# --- proxy iterator semantics ------------------------------------------------


def test_stream_records_once_on_explicit_close_partial() -> None:
    """A stream closed mid-way is also recorded exactly once (loss prevention)."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
    it = iter(stream)
    next(it)  # consume just one chunk, then stop
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 0
    stream.close()
    assert len(rec._buffer) == 1
    # A double close does not add another record.
    stream.close()
    assert len(rec._buffer) == 1


def test_stream_supports_direct_next() -> None:
    """The proxy itself is an iterator: next(stream) passes through (regression guard for a missing __next__)."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
    first = next(stream)
    assert first is not None
    rest = list(stream)
    # The trailing usage-only chunk is filtered when injected, so 2 content chunks - 1 next() = 1.
    assert len(rest) == 1
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1


class _CtxStream:
    """A with-capable synchronous stream (__enter__ returns itself)."""

    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks
        self.closed = False

    def __iter__(self) -> Any:
        return iter(self._chunks)

    def __enter__(self) -> _CtxStream:
        return self

    def __exit__(self, *args: Any) -> bool:
        self.closed = True
        return False


def test_stream_with_block_records_and_delegates_exit() -> None:
    client = OpenAI()
    ctx = _CtxStream([_OAChunk("gpt-5.5"), _OAChunk("gpt-5.5", _OAUsage(300, 50, 0))])
    client.chat.completions.create = lambda **kw: ctx  # type: ignore[method-assign]
    wrap(client, ArgosvixConfig(**_CFG))
    with client.chat.completions.create(model="gpt-5.5", messages=[], stream=True) as s:
        for _chunk in s:
            break  # early exit
    rec = get_recorder(client)
    assert rec is not None
    # Recorded once on with-block exit, with __exit__ delegated to the underlying stream.
    assert len(rec._buffer) == 1
    assert ctx.closed is True


def test_openai_stream_injects_include_usage() -> None:
    """include_usage is auto-injected for streaming calls."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    list(client.chat.completions.create(model="gpt-5.5", messages=[], stream=True))
    last = client.chat.completions.last_call
    assert last is not None
    assert last.get("stream_options", {}).get("include_usage") is True


def test_openai_stream_respects_explicit_include_usage_false() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    list(
        client.chat.completions.create(
            model="gpt-5.5", messages=[], stream=True, stream_options={"include_usage": False}
        )
    )
    last = client.chat.completions.last_call
    assert last is not None
    assert last.get("stream_options", {}).get("include_usage") is False
