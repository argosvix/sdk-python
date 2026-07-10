"""Regression tests for the Python parity fixes:

- OpenAI Responses API (client.responses.create): non-streaming recording plus
  gate/warn for streaming.
- Best-effort isolation so the recording path never breaks the host call.
- Record IDs are 128-bit (full uuid4 hex).

Since installing the real OpenAI SDK is optional, dummy classes are used (same
approach as the existing test_wrap.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap
from argosvix.recorder import generate_id

# --- Responses API fakes -------------------------------------------------------


class FakeResponsesUsage:
    def __init__(self, inp: int, out: int) -> None:
        self.input_tokens = inp
        self.output_tokens = out
        self.total_tokens = inp + out


class FakeResponse:
    def __init__(self, model: str, inp: int, out: int) -> None:
        self.model = model
        self.usage = FakeResponsesUsage(inp, out)


@dataclass
class FakeResponsesResource:
    last_call: dict[str, Any] | None = None
    stream_return: Any = None

    def create(self, **kwargs: Any) -> Any:
        self.last_call = kwargs
        if kwargs.get("stream"):
            return self.stream_return
        return FakeResponse(model=kwargs["model"], inp=30, out=12)


class OpenAI:
    """A fake with only responses (constructor name OpenAI triggers openai provider detection)."""

    def __init__(self) -> None:
        self.responses = FakeResponsesResource(stream_return=iter([1, 2, 3]))


# --- Responses non-streaming recording -----------------------------------------


def test_responses_nonstream_records_with_responses_usage_shape() -> None:
    client = wrap(OpenAI(), ArgosvixConfig(api_key="argosvix_live_test"))
    resp = client.responses.create(model="gpt-5.5", input="hi")
    assert isinstance(resp, FakeResponse)  # the original response passes through
    rec = get_recorder(client)
    assert rec is not None
    records = rec._buffer
    assert len(records) == 1
    # The Responses usage shape (input_tokens/output_tokens) is mapped correctly.
    assert records[0].prompt_tokens == 30
    assert records[0].completion_tokens == 12
    assert records[0].total_tokens == 42
    assert records[0].provider == "openai"


def test_responses_stream_passes_through_values() -> None:
    # Pass-through is preserved even for non-event-shaped streams (values that are
    # not Responses events). With the proxy attached, if no completed event arrives
    # the call is recorded with usage 0 (the record is not lost).
    client = wrap(OpenAI(), ArgosvixConfig(api_key="argosvix_live_test"))
    stream = client.responses.create(model="gpt-5.5", input="hi", stream=True)
    assert list(stream) == [1, 2, 3]  # values pass through untouched
    rec = get_recorder(client)
    assert rec is not None


def test_wrap_openai_responses_only_client_is_detected() -> None:
    # A client with only responses (no chat.completions) is still treated as wrapped.
    client = OpenAI()
    result = wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    assert get_recorder(result) is not None


# --- Record isolation (never break the host) -------------------------------------


class BoomUsage:
    """Throws on usage access, reproducing a recording path that throws."""

    @property
    def input_tokens(self) -> int:
        raise RuntimeError("boom in token extraction")


class BoomResponse:
    def __init__(self, model: str) -> None:
        self.model = model
        self.usage = BoomUsage()


@dataclass
class BoomResponsesResource:
    def create(self, **kwargs: Any) -> Any:
        return BoomResponse(model=kwargs["model"])


class OpenAIBoom:
    def __init__(self) -> None:
        self.responses = BoomResponsesResource()


def test_record_helper_exception_does_not_break_host_call() -> None:
    # Even when the provider call succeeded but the recording path throws, the host
    # still receives the normal response (best-effort isolation via @_best_effort).
    client = wrap(OpenAIBoom(), ArgosvixConfig(api_key="argosvix_live_test"))
    resp = client.responses.create(model="gpt-5.5", input="hi")
    assert isinstance(resp, BoomResponse)  # no exception leaks; the original response returns


# --- 128-bit record IDs ----------------------------------------------------------


def test_generate_id_is_128bit_hex() -> None:
    rid = generate_id()
    assert rid.startswith("call_")
    hex_part = rid[len("call_") :]
    assert len(hex_part) == 32  # 32 hex = 128-bit (previously 16 = 64-bit)
    int(hex_part, 16)  # confirms everything is hex (non-hex would raise ValueError)



class GenericProxy:
    """A responses-only OpenAI-compatible proxy whose class name does not contain openai."""

    def __init__(self) -> None:
        self.responses = FakeResponsesResource(stream_return=iter([1, 2, 3]))


def test_responses_only_non_openai_named_client_is_detected() -> None:
    # A client whose constructor name does not contain openai but that has only
    # responses is still detected as openai, so wrap does not become a no-op
    # (gate/record are not bypassed).
    client = wrap(GenericProxy(), ArgosvixConfig(api_key="argosvix_live_test"))
    assert get_recorder(client) is not None
    client.responses.create(model="gpt-5.5", input="hi")
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1



# ----------------------------------------------------------------------
# session_id + tool_calls (TS parity)
# ----------------------------------------------------------------------


class ToolFn:
    def __init__(s, name, arguments):
        s.name = name
        s.arguments = arguments


class ToolCall:
    def __init__(s, name, arguments):
        s.function = ToolFn(name, arguments)


class MessageWithTools:
    def __init__(s):
        s.content = None
        s.tool_calls = [ToolCall("send_mail", '{"to": "taro@example.com"}')]


class ChoiceWithTools:
    def __init__(s):
        s.message = MessageWithTools()


class ToolResponse:
    def __init__(s, model):
        s.model = model
        s.usage = None
        s.choices = [ChoiceWithTools()]


class ToolCompletions:
    def create(s, **kw):
        return ToolResponse(kw["model"])


class ToolChat:
    def __init__(s):
        s.completions = ToolCompletions()


class ToolOpenAI:  # detected as openai via the ctor name (avoids clashing with the existing OpenAI)
    def __init__(s):
        s.chat = ToolChat()


def _record_for(config_kwargs):
    from argosvix import ArgosvixConfig, get_recorder, wrap

    client = wrap(ToolOpenAI(), ArgosvixConfig(api_key="argosvix_live_test", **config_kwargs))
    client.chat.completions.create(model="gpt-5.5", messages=[{"role": "user", "content": "hi"}])
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    return rec._buffer[0]


def test_session_id_carries_to_record_and_wire() -> None:
    r = _record_for({"session_id": "sess_abc123"})
    assert r.session_id == "sess_abc123"
    assert r.to_dict()["sessionId"] == "sess_abc123"


def test_tool_calls_captured_and_redacted_with_capture_content() -> None:
    r = _record_for({"capture_content": True})
    assert r.tool_calls is not None and len(r.tool_calls) == 1
    tc = r.tool_calls[0]
    assert tc["name"] == "send_mail"
    # PII inside arguments is redacted, and the counts are merged into redaction_metadata.
    assert "taro@example.com" not in tc["arguments"]
    assert "[REDACTED_EMAIL]" in tc["arguments"]
    assert r.pii_redacted is True
    assert r.redaction_metadata is not None and r.redaction_metadata.get("email") == 1
    assert r.to_dict()["toolCalls"][0]["name"] == "send_mail"


def test_tool_calls_absent_without_capture_content() -> None:
    # With capture_content=False (the default), tool_calls are not sent (same as the TS strip behavior).
    r = _record_for({})
    assert r.tool_calls is None
    assert "toolCalls" not in r.to_dict()



def test_responses_capture_content_extracts_body_and_tools() -> None:
    from argosvix import ArgosvixConfig, get_recorder, wrap

    class RUsage:
        input_tokens = 5
        output_tokens = 3
        total_tokens = 8

    class RespWithOutput:
        def __init__(s, model):
            s.model = model
            s.usage = RUsage()
            s.output_text = ""
            s.output = [
                {"type": "message", "content": [{"type": "output_text", "text": "答えは taro@example.com"}]},
                {"type": "function_call", "name": "send", "arguments": '{"to": "hana@example.jp"}'},
            ]

    class RResource:
        def create(s, **kw):
            return RespWithOutput(kw["model"])

    class ProxyO:
        def __init__(s):
            s.responses = RResource()

    client = wrap(ProxyO(), ArgosvixConfig(api_key="argosvix_live_test", capture_content=True))
    client.responses.create(model="gpt-5.5", input="質問")
    r = get_recorder(client)._buffer[0]
    # Completion body (output[] is walked when output_text is empty) + PII redaction.
    assert r.completion_body is not None and "[REDACTED_EMAIL]" in r.completion_body
    assert "taro@example.com" not in r.completion_body
    # Prompt body (input).
    assert r.prompt_body == "質問"
    # tool_calls (extracted from function_call; PII in arguments is also redacted).
    assert r.tool_calls is not None and r.tool_calls[0]["name"] == "send"
    assert "[REDACTED_EMAIL]" in r.tool_calls[0]["arguments"]
    # The audit fields show 2 emails (completion + tool args).
    assert r.pii_redacted is True and r.redaction_metadata.get("email") == 2



# ----------------------------------------------------------------------
# Responses API streaming recording (implemented in both SDKs together)
# ----------------------------------------------------------------------


class _RespEvent:
    def __init__(self, type_, delta=None, response=None):
        self.type = type_
        if delta is not None:
            self.delta = delta
        if response is not None:
            self.response = response


class _RespUsageObj:
    input_tokens = 12
    output_tokens = 7
    total_tokens = 19


class _CompletedResp:
    model = "gpt-5.5"
    usage = _RespUsageObj()


class _RespStream:
    def __init__(self, events):
        self._it = iter(events)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._it)


def _responses_stream_client(events):
    class RResource:
        def create(self, **kw):
            if kw.get("stream"):
                return _RespStream(events)
            raise AssertionError("non-stream not used")

    class ProxyO:
        def __init__(self):
            self.responses = RResource()

    return ProxyO()


def _events():
    return [
        _RespEvent("response.created"),
        _RespEvent("response.output_text.delta", delta="Hello "),
        _RespEvent("response.output_text.delta", delta="world"),
        _RespEvent("response.completed", response=_CompletedResp()),
    ]


def test_responses_stream_records_on_completion() -> None:
    client = wrap(_responses_stream_client(_events()), ArgosvixConfig(api_key="argosvix_live_test"))
    stream = client.responses.create(model="gpt-5.5", input="hi", stream=True)
    events = list(stream)
    assert len(events) == 4  # all events pass through
    r = get_recorder(client)._buffer[0]
    assert r.provider == "openai" and r.model == "gpt-5.5"
    assert r.prompt_tokens == 12 and r.completion_tokens == 7  # usage from completed


def test_responses_stream_early_break_records_once() -> None:
    client = wrap(_responses_stream_client(_events()), ArgosvixConfig(api_key="argosvix_live_test"))
    stream = client.responses.create(model="gpt-5.5", input="hi", stream=True)
    # Break out of a plain for loop while keeping the stream variable (the typical
    # real-user pattern). With the generator __iter__, the for loop's internal
    # iterator is GC'd on break, running close->record (the record is not lost even
    # without an explicit close()).
    for _e in stream:
        break
    r = get_recorder(client)
    assert len(r._buffer) == 1  # recorded once even on a cutoff (the old implementation recorded 0)
    assert r._buffer[0].prompt_tokens == 0  # completed never arrived = usage 0


def test_responses_stream_capture_accumulates_body() -> None:
    client = wrap(
        _responses_stream_client(_events()),
        ArgosvixConfig(api_key="argosvix_live_test", capture_content=True),
    )
    stream = client.responses.create(model="gpt-5.5", input="質問", stream=True)
    list(stream)
    r = get_recorder(client)._buffer[0]
    assert r.completion_body == "Hello world"  # accumulated deltas
    assert r.prompt_body == "質問"



def test_responses_stream_error_event_records_error() -> None:
    events = [
        _RespEvent("response.output_text.delta", delta="partial"),
        _RespEvent("error"),
    ]
    setattr(events[1], "message", "rate limited")
    client = wrap(_responses_stream_client(events), ArgosvixConfig(api_key="argosvix_live_test"))
    list(client.responses.create(model="gpt-5.5", input="hi", stream=True))
    r = get_recorder(client)._buffer[0]
    # An error event becomes an error record, not a 0-token success.
    assert r.error == "rate limited"
    assert r.prompt_tokens == 0


def test_responses_stream_eof_without_completed_is_truncated() -> None:
    # EOF without a completed event is not treated as a clean success.
    events = [_RespEvent("response.output_text.delta", delta="Hello")]
    client = wrap(
        _responses_stream_client(events),
        ArgosvixConfig(api_key="argosvix_live_test", capture_content=True),
    )
    list(client.responses.create(model="gpt-5.5", input="q", stream=True))
    r = get_recorder(client)._buffer[0]
    assert "…[truncated]" in (r.completion_body or "")  # carries the truncation marker


def test_responses_stream_refusal_delta_captured() -> None:
    events = [
        _RespEvent("response.refusal.delta", delta="申し訳ありませんが対応できません"),
        _RespEvent("response.completed", response=_CompletedResp()),
    ]
    client = wrap(
        _responses_stream_client(events),
        ArgosvixConfig(api_key="argosvix_live_test", capture_content=True),
    )
    list(client.responses.create(model="gpt-5.5", input="q", stream=True))
    r = get_recorder(client)._buffer[0]
    # Refusal bodies also go into completionBody (they used to be missed).
    assert r.completion_body == "申し訳ありませんが対応できません"



def test_responses_stream_async_records_via_aclose() -> None:
    # An async early cutoff is not recorded immediately by `async for: break`
    # (Python semantics). Verify that an explicit `await stream.aclose()` (or
    # async with) records reliably.
    import asyncio

    class _AsyncRespStream:
        def __init__(self, events):
            self._events = events
            self._i = 0

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self._i >= len(self._events):
                raise StopAsyncIteration
            e = self._events[self._i]
            self._i += 1
            return e

    class _AsyncRResource:
        async def create(self, **kw):
            return _AsyncRespStream(
                [
                    _RespEvent("response.output_text.delta", delta="hi"),
                    _RespEvent("response.completed", response=_CompletedResp()),
                ]
            )

    class _AsyncProxy:
        def __init__(self):
            self.responses = _AsyncRResource()

    async def run():
        client = wrap(_AsyncProxy(), ArgosvixConfig(api_key="argosvix_live_test"))
        stream = await client.responses.create(model="gpt-5.5", input="x", stream=True)
        async for _e in stream:  # noqa: B007
            break  # early cutoff (immediate recording is not guaranteed at this point)
        await stream.aclose()  # explicit aclose records reliably
        return get_recorder(client)

    rec = asyncio.run(run())
    assert rec is not None and len(rec._buffer) == 1  # recorded once after aclose
