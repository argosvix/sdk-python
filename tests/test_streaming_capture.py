"""Tests for streaming plaintext capture.

prompt_body comes from the entry snapshot; completion_body from text-delta
accumulation in the existing stream handlers (256KB cap + truncation marker).
Redaction is applied at attach time (_capture_bodies). Per-provider happy path /
over-limit / mid-stream exception / capture_content disabled / redaction cases are
pinned as mirrors of the TS SDK (streamingCapture.test.ts).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap
from argosvix.client import _INGEST_MAX_BODY_UNITS

_CFG = dict(api_key="argosvix_live_test", flush_interval_ms=60_000)
_TRUNCATED = "…[truncated]"


# --- OpenAI Chat fake stream -------------------------------------------------


class _Delta:
    def __init__(self, content: Any) -> None:
        self.content = content


class _Choice:
    def __init__(self, content: Any) -> None:
        self.delta = _Delta(content)


class _OAUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion
        self.prompt_tokens_details = None


class _OAChunk:
    def __init__(self, content: Any = None, usage: Any = None) -> None:
        self.model = "gpt-5.5"
        self.choices = [_Choice(content)] if content is not None else []
        self.usage = usage


def _oa_chunks(texts: list[str]) -> list[_OAChunk]:
    return [*(_OAChunk(t) for t in texts), _OAChunk(usage=_OAUsage(10, 3))]


class _OAStreamCompletions:
    def __init__(self, chunks: Any) -> None:
        self._chunks = chunks

    def create(self, **kwargs: Any) -> Any:
        return iter(self._chunks) if isinstance(self._chunks, list) else self._chunks()


class _OAClient:
    def __init__(self, chunks: Any) -> None:
        self.chat = type("Chat", (), {})()
        self.chat.completions = _OAStreamCompletions(chunks)


def _openai_client(chunks: Any, **cfg: Any) -> Any:
    client = _OAClient(chunks)
    wrap(client, ArgosvixConfig(**{**_CFG, **cfg}))
    return client


def test_openai_stream_capture_normal() -> None:
    """Happy path: three delta pieces join into completion_body; prompt_body is the entry snapshot."""
    client = _openai_client(_oa_chunks(["Hel", "lo ", "world"]), capture_content=True)
    messages = [{"role": "user", "content": "hi"}]
    list(client.chat.completions.create(model="gpt-5.5", messages=messages, stream=True))
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "Hello world"
    # Usage aggregation is unchanged (accumulation does not break the existing finalize).
    assert record.prompt_tokens == 10
    assert record.completion_tokens == 3


def test_openai_stream_capture_disabled() -> None:
    """With capture_content disabled (unset), no body is attached."""
    client = _openai_client(_oa_chunks(["Hello"]))
    list(
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    assert record.prompt_body is None
    assert record.completion_body is None


def test_openai_stream_capture_truncates_over_limit() -> None:
    """Over the limit: accumulation caps at 256KB (memory defense); the record is
    truncated to the 64K-unit ingest limit.

    The backend rejects records whose promptBody / completionBody exceed 64 * 1024
    code units outright, so the sent body fits within 64K units including the marker
    via _truncate_body_for_ingest (the old 256KB contract remains only as the memory cap).
    """
    # Insert whitespace (the redaction email regex goes quadratic on very long contiguous tokens).
    big = ("a" * 99 + " ") * 1_200  # 120,000 bytes per piece; 3 pieces = 360KB > 262,144
    client = _openai_client(_oa_chunks([big, big, big]), capture_content=True)
    list(
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    body = rec._buffer[0].completion_body
    assert body is not None
    assert body.endswith(_TRUNCATED)
    # ASCII is 1 character = 1 UTF-16 unit; exactly at the ingest limit including the marker.
    assert len(body) == _INGEST_MAX_BODY_UNITS


def test_openai_stream_capture_multibyte_boundary() -> None:
    """Multibyte bodies are also rounded to the ingest limit (in UTF-16 units) without breaking character boundaries."""
    jp = "あああ " * 12_500  # 125,000 bytes per piece; 3 pieces = 375,000 bytes
    client = _openai_client(_oa_chunks([jp, jp, jp]), capture_content=True)
    list(
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    body = rec._buffer[0].completion_body
    assert body is not None and body.endswith(_TRUNCATED)
    text_part = body[: -len(_TRUNCATED)]
    # "あ" is BMP = 1 unit; fits exactly at the ingest limit including the marker.
    assert len(body.encode("utf-16-le")) // 2 == _INGEST_MAX_BODY_UNITS
    assert "�" not in text_part
    text_part.encode("utf-8")  # no lone surrogates = JSON-sendable


def test_openai_stream_capture_error_partial_body() -> None:
    """Mid-stream exception: the body-so-far plus the truncation marker lands on the error record."""

    def _boom() -> Any:
        yield _OAChunk("part1 ")
        yield _OAChunk("part2")
        raise RuntimeError("mid-stream boom")

    client = _openai_client(lambda: _boom(), capture_content=True)
    messages = [{"role": "user", "content": "hi"}]
    stream = client.chat.completions.create(model="gpt-5.5", messages=messages, stream=True)
    try:
        list(stream)
        raise AssertionError("must raise")
    except RuntimeError:
        pass
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.error is not None and "mid-stream boom" in record.error
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "part1 part2" + _TRUNCATED


def test_openai_stream_capture_early_close_marks_truncated() -> None:
    """Early cutoff (close): recorded exactly once with the partial body plus the truncation marker."""
    client = _openai_client(_oa_chunks(["first ", "second"]), capture_content=True)
    stream = client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    next(stream)
    stream.close()
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    assert rec._buffer[0].completion_body == "first " + _TRUNCATED


def test_openai_stream_capture_redacts_pii() -> None:
    """Redaction: PII in the accumulated body is masked at attach time."""
    client = _openai_client(
        _oa_chunks(["reach me at ", "taro@example.com"]), capture_content=True
    )
    list(
        client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "mail is hana@example.jp"}],
            stream=True,
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    assert record.completion_body == "reach me at [REDACTED_EMAIL]"
    assert record.prompt_body is not None
    assert "hana@example.jp" not in record.prompt_body
    assert "[REDACTED_EMAIL]" in record.prompt_body


def test_openai_async_stream_capture() -> None:
    """The async path (_AsyncRecordingStream) also accumulates deltas, with no marker on a completed run."""

    class _AsyncStream:
        def __init__(self, chunks: list[Any]) -> None:
            self._iter = iter(chunks)

        def __aiter__(self) -> Any:
            return self

        async def __anext__(self) -> Any:
            try:
                return next(self._iter)
            except StopIteration:
                raise StopAsyncIteration from None

    class _AsyncCompletions:
        async def create(self, **kwargs: Any) -> Any:
            return _AsyncStream(_oa_chunks(["非同期", "でも", "動く"]))

    class _AsyncClient:
        def __init__(self) -> None:
            self.chat = type("Chat", (), {})()
            self.chat.completions = _AsyncCompletions()

    client = _AsyncClient()
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))

    async def _run() -> None:
        stream = await client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}], stream=True
        )
        async for _chunk in stream:
            pass

    asyncio.run(_run())
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    assert rec._buffer[0].completion_body == "非同期でも動く"


# --- Anthropic fake stream ---------------------------------------------------


class _AntUsage:
    def __init__(self, input_tokens: int = 0, output_tokens: int = 0) -> None:
        self.input_tokens = input_tokens
        self.cache_read_input_tokens = 0
        self.cache_creation_input_tokens = 0
        self.output_tokens = output_tokens


class _AntMessage:
    def __init__(self, model: str, usage: _AntUsage) -> None:
        self.model = model
        self.usage = usage


class _AntDelta:
    def __init__(self, type_: str, text: Any = None) -> None:
        self.type = type_
        self.text = text


class _AntEvent:
    def __init__(
        self, type_: str, message: Any = None, usage: Any = None, delta: Any = None
    ) -> None:
        self.type = type_
        self.message = message
        self.usage = usage
        self.delta = delta


def _ant_events(texts: list[str]) -> list[_AntEvent]:
    return [
        _AntEvent(
            "message_start",
            message=_AntMessage("claude-opus-4-8", _AntUsage(input_tokens=20, output_tokens=1)),
        ),
        *(
            _AntEvent("content_block_delta", delta=_AntDelta("text_delta", t))
            for t in texts
        ),
        _AntEvent("message_delta", usage=_AntUsage(output_tokens=9)),
    ]


class _AntMessages:
    def __init__(self, events: Any) -> None:
        self._events = events

    def create(self, **kwargs: Any) -> Any:
        return iter(self._events) if isinstance(self._events, list) else self._events()


class _AntClient:
    def __init__(self, events: Any) -> None:
        self.messages = _AntMessages(events)


def test_anthropic_stream_capture_normal() -> None:
    """Happy path: content_block_delta text_deltas join into completion_body."""
    client = _AntClient(_ant_events(["こん", "にち", "は"]))
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    messages = [{"role": "user", "content": "挨拶して"}]
    list(client.messages.create(model="claude-opus-4-8", messages=messages, stream=True))
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "こんにちは"
    assert record.completion_tokens == 9


def test_anthropic_stream_capture_skips_non_text_delta() -> None:
    """Tool-argument deltas (anything other than text_delta) are not accumulated."""
    events = [
        _AntEvent("content_block_delta", delta=_AntDelta("text_delta", "ok")),
        _AntEvent("content_block_delta", delta=_AntDelta("input_json_delta", '{"a":1}')),
    ]
    client = _AntClient(events)
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    list(
        client.messages.create(
            model="claude-opus-4-8", messages=[{"role": "user", "content": "hi"}], stream=True
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].completion_body == "ok"


def test_anthropic_stream_capture_error_partial_body() -> None:
    """Mid-stream exception: partial body plus the truncation marker."""

    def _boom() -> Any:
        yield _AntEvent("content_block_delta", delta=_AntDelta("text_delta", "途中まで"))
        raise RuntimeError("anthropic boom")

    client = _AntClient(lambda: _boom())
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    stream = client.messages.create(
        model="claude-opus-4-8", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    try:
        list(stream)
        raise AssertionError("must raise")
    except RuntimeError:
        pass
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    assert record.error is not None and "anthropic boom" in record.error
    assert record.completion_body == "途中まで" + _TRUNCATED


def test_anthropic_stream_capture_disabled() -> None:
    client = _AntClient(_ant_events(["hello"]))
    wrap(client, ArgosvixConfig(**_CFG))
    list(
        client.messages.create(
            model="claude-opus-4-8", messages=[{"role": "user", "content": "hi"}], stream=True
        )
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].prompt_body is None
    assert rec._buffer[0].completion_body is None


# --- Gemini fake streams -----------------------------------------------------


class _GemUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_token_count = prompt
        self.candidates_token_count = completion
        self.total_token_count = prompt + completion
        self.cached_content_token_count = 0


class _GemChunk:
    def __init__(self, text: Any = None, usage: Any = None) -> None:
        self.text = text
        self.usage_metadata = usage


class _GemStreamModels:
    """The new google-genai's main streaming path: generate_content_stream."""

    def __init__(self, chunks: Any) -> None:
        self._chunks = chunks

    def generate_content(self, **kwargs: Any) -> Any:  # for wrap detection (non-streaming)
        return _GemChunk()

    def generate_content_stream(self, **kwargs: Any) -> Any:
        return iter(self._chunks) if isinstance(self._chunks, list) else self._chunks()


class _GenAIStreamClient:
    def __init__(self, chunks: Any) -> None:
        self.models = _GemStreamModels(chunks)


def test_gemini_stream_capture_normal() -> None:
    """Happy path: chunk.text (a str property) deltas join; prompt_body is contents."""
    chunks = [_GemChunk("新SDK "), _GemChunk("です", _GemUsage(4, 2))]
    client = _GenAIStreamClient(chunks)
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    list(client.models.generate_content_stream(model="gemini-3-flash", contents="調子は?"))
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.prompt_body == "調子は?"
    assert record.completion_body == "新SDK です"
    assert record.prompt_tokens == 4


def test_gemini_stream_capture_parts_fallback() -> None:
    """Falls back to candidates[0].content.parts[].text when text is absent."""

    class _Part:
        def __init__(self, text: str) -> None:
            self.text = text

    class _Content:
        def __init__(self, texts: list[str]) -> None:
            self.parts = [_Part(t) for t in texts]

    class _Candidate:
        def __init__(self, texts: list[str]) -> None:
            self.content = _Content(texts)

    class _PartsChunk:
        def __init__(self, texts: list[str]) -> None:
            self.candidates = [_Candidate(texts)]
            self.usage_metadata = None

    client = _GenAIStreamClient([_PartsChunk(["parts "]), _PartsChunk(["経由"])])
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    list(client.models.generate_content_stream(model="gemini-3-flash", contents="hi"))
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].completion_body == "parts 経由"


def test_gemini_stream_capture_text_property_raises() -> None:
    """Legacy compatibility: when the .text property raises, accumulation gives up without breaking."""

    class _RaisingChunk:
        usage_metadata = None
        candidates: list[Any] = []

        @property
        def text(self) -> str:
            raise ValueError("no candidate")

    client = _GenAIStreamClient([_RaisingChunk(), _GemChunk("安全", _GemUsage(1, 1))])
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    list(client.models.generate_content_stream(model="gemini-3-flash", contents="hi"))
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    assert rec._buffer[0].completion_body == "安全"


def test_gemini_legacy_stream_kwarg_capture() -> None:
    """The legacy generate_content(stream=True) path also gets delta accumulation plus the prompt snapshot."""

    class _LegacyModels:
        def generate_content(self, **kwargs: Any) -> Any:
            if kwargs.get("stream"):
                return iter([_GemChunk("legacy "), _GemChunk("ok", _GemUsage(2, 1))])
            return _GemChunk()

    class _LegacyGenAIClient:  # class name contains "genai" to trigger provider detection
        def __init__(self) -> None:
            self.models = _LegacyModels()

    client = _LegacyGenAIClient()
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    list(client.models.generate_content(model="gemini-3-flash", contents="hi", stream=True))
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    assert rec._buffer[0].prompt_body == "hi"
    assert rec._buffer[0].completion_body == "legacy ok"


def test_gemini_stream_capture_error_partial_body() -> None:
    """Mid-stream exception: partial body plus the truncation marker."""

    def _boom() -> Any:
        yield _GemChunk("半分")
        raise RuntimeError("gemini boom")

    client = _GenAIStreamClient(lambda: _boom())
    wrap(client, ArgosvixConfig(**{**_CFG, "capture_content": True}))
    stream = client.models.generate_content_stream(model="gemini-3-flash", contents="hi")
    try:
        list(stream)
        raise AssertionError("must raise")
    except RuntimeError:
        pass
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    assert record.error is not None and "gemini boom" in record.error
    assert record.completion_body == "半分" + _TRUNCATED


def test_gemini_stream_capture_disabled() -> None:
    client = _GenAIStreamClient([_GemChunk("x", _GemUsage(1, 1))])
    wrap(client, ArgosvixConfig(**_CFG))
    list(client.models.generate_content_stream(model="gemini-3-flash", contents="hi"))
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].prompt_body is None
    assert rec._buffer[0].completion_body is None
