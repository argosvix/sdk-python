"""Mistral wrap tests (dummy classes; no mistralai install required)."""

from __future__ import annotations

from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


class FakeMistralUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion


class FakeMistralResponse:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeMistralUsage(prompt, completion)


class FakeMistralChat:
    def complete(self, **kwargs: Any) -> FakeMistralResponse:
        return FakeMistralResponse(model=kwargs["model"], prompt=80, completion=40)


class Mistral:
    """Fake mistralai client. Constructor name detected as mistral provider."""

    def __init__(self) -> None:
        self.chat = FakeMistralChat()


def test_mistral_wrap_records_call() -> None:
    client = Mistral()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test",
            tags={"team": "platform"},
            flush_interval_ms=60_000,
        ),
    )
    resp = client.chat.complete(
        model="mistral-large-latest",
        messages=[{"role": "user", "content": "hi"}],
    )
    assert resp.model == "mistral-large-latest"
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "mistral"
    assert record.model == "mistral-large-latest"
    assert record.prompt_tokens == 80
    assert record.completion_tokens == 40
    assert record.total_tokens == 120
    # mistral-large-latest = 0.5 input + 1.5 output per 1M (2026-07-13 official)
    # cost: 80/1M * 0.5 + 40/1M * 1.5 = 0.00004 + 0.00006 = 0.0001
    assert abs(record.cost_usd - 0.0001) < 1e-6
    assert record.tags == {"team": "platform"}
    rec.close()



# ----------------------------------------------------------------------
# chat.stream recording: the EventStream (CM + iterator) is proxy-wrapped
# ----------------------------------------------------------------------


class FakeDelta:
    def __init__(self, content: str) -> None:
        self.content = content


class FakeChoice:
    def __init__(self, content: str) -> None:
        self.delta = FakeDelta(content)


class FakeChunk:
    def __init__(self, content: str, model: str | None = None, usage: Any = None) -> None:
        self.choices = [FakeChoice(content)]
        if model is not None:
            self.model = model
        if usage is not None:
            self.usage = usage


class FakeEvent:
    """Mistral CompletionEvent shape: the chunk payload rides on .data."""

    def __init__(self, chunk: FakeChunk) -> None:
        self.data = chunk


class FakeEventStream:
    """The mistralai EventStream shape: context manager + iterator."""

    def __init__(self, events: list[FakeEvent]) -> None:
        self._events = iter(events)
        self.closed = False

    def __enter__(self) -> "FakeEventStream":
        return self

    def __exit__(self, *args: Any) -> None:
        self.closed = True

    def __iter__(self) -> "FakeEventStream":
        return self

    def __next__(self) -> FakeEvent:
        return next(self._events)


def _streaming_client(events: list[FakeEvent]) -> Any:
    class StreamChat:
        def complete(self, **kwargs: Any) -> FakeMistralResponse:
            return FakeMistralResponse(model=kwargs["model"], prompt=1, completion=1)

        def stream(self, **kwargs: Any) -> FakeEventStream:
            return FakeEventStream(events)

    class Mistral:
        def __init__(self) -> None:
            self.chat = StreamChat()

    return Mistral()


def _events_with_usage() -> list[FakeEvent]:
    return [
        FakeEvent(FakeChunk("スト", model="mistral-large-latest")),
        FakeEvent(FakeChunk("リーム")),
        FakeEvent(FakeChunk("完走", usage=FakeMistralUsage(50, 20))),
    ]


def test_mistral_stream_records_on_completion() -> None:
    client = _streaming_client(_events_with_usage())
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    with client.chat.stream(model="mistral-large-latest", messages=[]) as stream:
        chunks = [e for e in stream]
    assert len(chunks) == 3
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    r = rec._buffer[0]
    assert r.provider == "mistral"
    assert r.model == "mistral-large-latest"
    assert r.prompt_tokens == 50 and r.completion_tokens == 20  # usage from the final event
    assert r.ttft_ms is not None  # TTFT flows into the record


def test_mistral_stream_early_break_records_once() -> None:
    client = _streaming_client(_events_with_usage())
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    with client.chat.stream(model="mistral-large-latest", messages=[]) as stream:
        for _e in stream:
            break  # cut off after 1 event; the old implementation (warn only) recorded nothing
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1  # recorded exactly once even on a cutoff
    assert rec._buffer[0].prompt_tokens == 0  # usage never arrived = recorded with 0 tokens


def test_mistral_stream_capture_content_accumulates_body() -> None:
    client = _streaming_client(_events_with_usage())
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", capture_content=True))
    with client.chat.stream(
        model="mistral-large-latest", messages=[{"role": "user", "content": "こんにちは"}]
    ) as stream:
        for _e in stream:
            pass
    rec = get_recorder(client)
    assert rec is not None and len(rec._buffer) == 1
    assert rec._buffer[0].completion_body == "ストリーム完走"
