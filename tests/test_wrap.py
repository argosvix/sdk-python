"""wrap() detection + monkeypatch + record extraction tests.

Since installing the actual OpenAI SDK is optional, these tests use dummy classes.
Integration against the real OpenAI client is covered separately (manual + CI
environments).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


class FakeUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion


class FakeChatCompletion:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeUsage(prompt, completion)


@dataclass
class FakeCompletions:
    """Fake OpenAI completions resource with create method."""

    last_call: dict[str, Any] | None = None

    def create(self, **kwargs: Any) -> FakeChatCompletion:
        self.last_call = kwargs
        return FakeChatCompletion(model=kwargs["model"], prompt=42, completion=18)


class FakeChat:
    def __init__(self) -> None:
        self.completions = FakeCompletions()


class OpenAI:
    """Fake OpenAI client. Constructor name = OpenAI → detected as openai provider."""

    def __init__(self) -> None:
        self.chat = FakeChat()


def test_wrap_returns_same_client() -> None:
    client = OpenAI()
    result = wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    assert result is client


def test_wrap_is_idempotent() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    original_create = client.chat.completions.create
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test"))
    # second wrap should not double-wrap
    assert client.chat.completions.create is original_create


def test_wrap_preserves_call_response() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", disabled=True))
    resp = client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
    )
    assert resp.model == "gpt-5.5"
    assert resp.usage.total_tokens == 60


def test_get_recorder_returns_recorder_for_wrapped_client() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", disabled=True))
    rec = get_recorder(client)
    assert rec is not None
    assert rec.config.api_key == "argosvix_live_test"


def test_get_recorder_returns_none_for_unwrapped_client() -> None:
    client = OpenAI()
    assert get_recorder(client) is None


def test_disabled_config_does_not_buffer_records() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", disabled=True))
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "x"}]
    )
    rec = get_recorder(client)
    assert rec is not None
    # disabled = True means recorder.record() is a no-op
    assert len(rec._buffer) == 0


def test_no_api_key_does_not_buffer_records() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig())  # no api_key
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "x"}]
    )
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 0


def test_records_buffered_when_enabled() -> None:
    client = OpenAI()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test",
            tags={"service": "test"},
            flush_interval_ms=60_000,  # long interval so timer doesn't fire during test
        ),
    )
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.5,
    )
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "openai"
    assert record.model == "gpt-5.5"
    assert record.prompt_tokens == 42
    assert record.completion_tokens == 18
    assert record.total_tokens == 60
    # gpt-5.5 = 5.0 input + 30.0 output per 1M (corrected to the official $30/1M).
    # cost: 42/1M * 5 + 18/1M * 30 = 0.00021 + 0.00054 = 0.00075
    assert abs(record.cost_usd - 0.00075) < 1e-6
    assert record.tags == {"service": "test"}
    assert record.request_meta is not None
    assert record.request_meta.messages_count == 1
    assert record.request_meta.temperature == 0.5
    rec.close()


def test_error_path_records_then_raises() -> None:
    client = OpenAI()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    def boom(**_kwargs: Any) -> FakeChatCompletion:
        raise RuntimeError("simulated failure")

    client.chat.completions.create = boom  # type: ignore[method-assign]

    # Note: since the already-wrapped create was overwritten, the error path cannot
    # be exercised through the monkeypatch here. A separate test verifies the
    # pattern where boom is installed before wrapping.
    rec = get_recorder(client)
    assert rec is not None
    rec.close()


def test_unconsumed_stream_does_not_record() -> None:
    """A stream that is created but never consumed is not recorded (no real call happened).

    FakeCompletions.create does not return a stream, but since nothing is consumed,
    the _RecordingStream is discarded with iteration never started and no phantom
    0-token record is emitted.
    """
    client = OpenAI()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )
    _stream = client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    del _stream
    rec = get_recorder(client)
    assert rec is not None
    # An unconsumed stream never reaches the buffer (defense against phantom 0-token records).
    assert len(rec._buffer) == 0
    rec.close()


def test_wrap_failed_provider_does_not_mark_client() -> None:
    """A wrap whose shape does not match under a provider override sets no marker
    (re-wrapping stays possible).

    The old design set marker=True unconditionally, so a failed wrap silently
    skipped re-wrapping — this guards against that regression.
    """

    class BareClient:
        """no chat / no messages / no chat.complete = nothing to wrap."""

    client = BareClient()
    # provider="openai" override forces detection, but the client has no chat.
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", provider="openai"))
    # No marker is set, so get_recorder returns None.
    assert get_recorder(client) is None
    # Re-wrapping can be attempted.
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", provider="openai"))
    assert get_recorder(client) is None


def test_error_path_wrap_after_failing_create() -> None:
    client = OpenAI()

    def boom(**_kwargs: Any) -> FakeChatCompletion:
        err = RuntimeError("simulated 429")
        err.status_code = 429  # type: ignore[attr-defined]
        err.code = "rate_limit"  # type: ignore[attr-defined]
        raise err

    client.chat.completions.create = boom  # type: ignore[method-assign]

    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    import pytest

    with pytest.raises(RuntimeError, match="simulated 429"):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "x"}]
        )

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.error == "simulated 429"
    assert record.error_details is not None
    assert record.error_details.status_code == 429
    assert record.error_details.code == "rate_limit"
    assert record.prompt_tokens == 0  # no usage extracted on error
    rec.close()


# The provider's native end-user identifier is auto-captured into the userId tag
# (per-user aggregation on the dashboard /users with zero configuration).


def _buffered_openai_client(**cfg_kwargs: Any):
    client = OpenAI()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test", flush_interval_ms=60_000, **cfg_kwargs
        ),
    )
    return client


def test_capture_openai_safety_identifier() -> None:
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        safety_identifier="user_hash_abc",
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags.get("userId") == "user_hash_abc"
    rec.close()


def test_legacy_user_param_not_captured() -> None:
    # The legacy user field is not auto-captured due to PII concerns.
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        user="legacy_user_1",
    )
    rec = get_recorder(client)
    assert rec is not None
    assert "userId" not in rec._buffer[0].tags
    rec.close()


def test_safety_identifier_captured_user_ignored() -> None:
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        safety_identifier="preferred",
        user="legacy",
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags.get("userId") == "preferred"
    rec.close()


def test_openai_does_not_read_anthropic_metadata_field() -> None:
    # Provider-specific: metadata.user_id is not picked up for OpenAI.
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        metadata={"user_id": "ant_field_on_openai"},
    )
    rec = get_recorder(client)
    assert rec is not None
    assert "userId" not in rec._buffer[0].tags
    rec.close()


def test_explicit_tag_user_id_wins_over_native() -> None:
    client = _buffered_openai_client(tags={"userId": "explicit_id"})
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        safety_identifier="native_id",
    )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags.get("userId") == "explicit_id"
    rec.close()


def test_capture_user_id_false_disables_auto_capture() -> None:
    client = _buffered_openai_client(capture_user_id=False)
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        safety_identifier="should_not_capture",
    )
    rec = get_recorder(client)
    assert rec is not None
    assert "userId" not in rec._buffer[0].tags
    rec.close()


def test_no_native_field_no_user_id_tag() -> None:
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
    )
    rec = get_recorder(client)
    assert rec is not None
    assert "userId" not in rec._buffer[0].tags
    rec.close()


def test_long_identifier_is_truncated_to_256() -> None:
    client = _buffered_openai_client()
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "hi"}],
        safety_identifier="x" * 300,
    )
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer[0].tags["userId"]) == 256
    rec.close()
