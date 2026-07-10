"""Anthropic wrap tests (dummy classes; no anthropic package install required)."""

from __future__ import annotations

from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


class FakeAnthropicUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.input_tokens = prompt
        self.output_tokens = completion


class FakeAnthropicMessage:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeAnthropicUsage(prompt, completion)


class FakeAnthropicMessages:
    def create(self, **kwargs: Any) -> FakeAnthropicMessage:
        return FakeAnthropicMessage(model=kwargs["model"], prompt=100, completion=50)


class Anthropic:
    """Fake Anthropic client. Constructor name detected as anthropic provider."""

    def __init__(self) -> None:
        self.messages = FakeAnthropicMessages()


def test_anthropic_wrap_records_call() -> None:
    client = Anthropic()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test",
            tags={"provider": "anthropic"},
            flush_interval_ms=60_000,
        ),
    )
    resp = client.messages.create(
        model="claude-opus-4",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=1024,
        temperature=0.7,
    )
    assert resp.model == "claude-opus-4"
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "anthropic"
    assert record.model == "claude-opus-4"
    assert record.prompt_tokens == 100
    assert record.completion_tokens == 50
    assert record.total_tokens == 150
    # claude-opus-4 = 15 input + 75 output per 1M
    # cost: 100/1M * 15 + 50/1M * 75 = 0.0015 + 0.00375 = 0.00525
    assert abs(record.cost_usd - 0.00525) < 1e-6
    assert record.tags == {"provider": "anthropic"}
    assert record.request_meta is not None
    assert record.request_meta.max_tokens == 1024
    assert record.request_meta.temperature == 0.7
    rec.close()


def test_anthropic_error_path_records_then_raises() -> None:
    client = Anthropic()

    def boom(**_kwargs: Any) -> FakeAnthropicMessage:
        err = RuntimeError("anthropic 529 overloaded")
        err.status_code = 529  # type: ignore[attr-defined]
        raise err

    client.messages.create = boom  # type: ignore[method-assign]

    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    import pytest

    with pytest.raises(RuntimeError, match="529 overloaded"):
        client.messages.create(model="claude-opus-4", messages=[])

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].error == "anthropic 529 overloaded"
    assert rec._buffer[0].error_details is not None
    assert rec._buffer[0].error_details.status_code == 529
    rec.close()


def test_anthropic_captures_metadata_user_id() -> None:
    # Anthropic's metadata.user_id is auto-captured into the userId tag.
    client = Anthropic()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )
    client.messages.create(
        model="claude-opus-4",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
        metadata={"user_id": "ant_user_9"},
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags.get("userId") == "ant_user_9"
    rec.close()
