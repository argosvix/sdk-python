"""Tests for capture_content (opt-in capture of prompt / completion bodies).

No real provider SDK install is required (the same dummy-class pattern as test_wrap.py).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


def _config(**overrides: Any) -> ArgosvixConfig:
    return ArgosvixConfig(
        api_key="argosvix_live_test",
        flush_interval_ms=60_000,
        **overrides,
    )


def _first_record(client: Any) -> Any:
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    rec._buffer.clear()  # so close()'s flush does not send to the real endpoint
    rec.close()
    return record


# ----------------------------------------------------------------------
# Fake clients (providers are detected via the constructor names)
# ----------------------------------------------------------------------


class FakeCompletions:
    def __init__(self, content: Any) -> None:
        self._content = content

    def create(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(prompt_tokens=42, completion_tokens=18, total_tokens=60),
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))],
        )


class OpenAI:
    def __init__(self, content: Any = "hello!") -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(content))


class FakeAnthropicMessages:
    def __init__(self, content: Any) -> None:
        self._content = content

    def create(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=100, output_tokens=50),
            content=self._content,
        )


class Anthropic:
    def __init__(self, content: Any) -> None:
        self.messages = FakeAnthropicMessages(content)


class FakeGeminiModels:
    def generate_content(self, model: str, contents: Any, **_kwargs: Any) -> Any:
        parts = [SimpleNamespace(text="gemini says hi"), SimpleNamespace(text="second line")]
        return SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=200, candidates_token_count=300, total_token_count=500
            ),
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts))],
        )


class GenAI:
    def __init__(self) -> None:
        self.models = FakeGeminiModels()


class FakeMistralChat:
    def complete(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(prompt_tokens=80, completion_tokens=40, total_tokens=120),
            choices=[SimpleNamespace(message=SimpleNamespace(content="mistral reply"))],
        )


class Mistral:
    def __init__(self) -> None:
        self.chat = FakeMistralChat()


# ----------------------------------------------------------------------
# Per-provider extraction
# ----------------------------------------------------------------------


def test_openai_capture_content_bodies() -> None:
    client = OpenAI(content="hello!")
    wrap(client, _config(capture_content=True))
    messages = [{"role": "user", "content": "こんにちは"}]
    client.chat.completions.create(model="gpt-5.5", messages=messages)
    record = _first_record(client)
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "hello!"


def test_anthropic_capture_content_bodies() -> None:
    content = [
        SimpleNamespace(type="text", text="こんにちは"),
        SimpleNamespace(type="text", text="2 行目"),
    ]
    client = Anthropic(content)
    wrap(client, _config(capture_content=True))
    messages = [{"role": "user", "content": "やあ"}]
    client.messages.create(model="claude-opus-4", messages=messages, max_tokens=100)
    record = _first_record(client)
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "こんにちは\n2 行目"


def test_gemini_capture_content_bodies() -> None:
    client = GenAI()
    wrap(client, _config(capture_content=True))
    client.models.generate_content(model="gemini-2.5-flash", contents="hello gemini")
    record = _first_record(client)
    assert record.prompt_body == "hello gemini"
    assert record.completion_body == "gemini says hi\nsecond line"


def test_mistral_capture_content_bodies() -> None:
    client = Mistral()
    wrap(client, _config(capture_content=True))
    messages = [{"role": "user", "content": "salut"}]
    client.chat.complete(model="mistral-large-latest", messages=messages)
    record = _first_record(client)
    assert record.prompt_body == json.dumps(messages, ensure_ascii=False)
    assert record.completion_body == "mistral reply"


# ----------------------------------------------------------------------
# Default off / PII redaction / wire format
# ----------------------------------------------------------------------


def test_capture_content_default_off() -> None:
    client = OpenAI(content="hello!")
    wrap(client, _config())  # capture_content unset = False
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
    )
    record = _first_record(client)
    assert record.prompt_body is None
    assert record.completion_body is None
    out = record.to_dict()
    assert "promptBody" not in out
    assert "completionBody" not in out


def test_capture_content_redacts_pii() -> None:
    client = OpenAI(content="連絡先は taro@example.com です")
    wrap(client, _config(capture_content=True))
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "私のメールは taro@example.com"}],
    )
    record = _first_record(client)
    assert record.completion_body == "連絡先は [REDACTED_EMAIL] です"
    assert record.prompt_body is not None
    assert "taro@example.com" not in record.prompt_body
    assert "[REDACTED_EMAIL]" in record.prompt_body


def test_capture_content_to_dict_uses_camel_case_keys() -> None:
    client = OpenAI(content="hi there")
    wrap(client, _config(capture_content=True))
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
    )
    record = _first_record(client)
    out = record.to_dict()
    assert out["promptBody"] == record.prompt_body
    assert out["completionBody"] == "hi there"
    assert "prompt_body" not in out
    assert "completion_body" not in out



# ----------------------------------------------------------------------
# Redaction audit fields (pii_redacted / redaction_metadata), TS SDK parity
# ----------------------------------------------------------------------


def test_capture_sets_pii_redacted_and_metadata_when_pii_present() -> None:
    client = OpenAI(content="連絡先は taro@example.com、予備 hana@example.jp です")
    wrap(client, _config(capture_content=True))
    client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "私の番号は 1.2.3.4 です"}],
    )
    record = _first_record(client)
    assert record.pii_redacted is True
    meta = record.redaction_metadata
    assert meta is not None
    # 2 emails in the completion + 1 ipv4 in the prompt are tallied together.
    assert meta.get("email") == 2
    assert meta.get("ipv4") == 1
    # The redactor carries the SDK version (audit axis for which version redacted).
    assert str(meta.get("redactor", "")).startswith("argosvix-python-sdk@")
    # Present on the wire (camelCase).
    out = record.to_dict()
    assert out["piiRedacted"] is True
    assert out["redactionMetadata"]["email"] == 2


def test_capture_no_pii_leaves_metadata_unset() -> None:
    client = OpenAI(content="just a normal reply")
    wrap(client, _config(capture_content=True))
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hello there"}]
    )
    record = _first_record(client)
    # Zero PII: pii_redacted / redaction_metadata stay unset (treated as null for
    # compatibility with existing records).
    assert record.pii_redacted is None
    assert record.redaction_metadata is None
    out = record.to_dict()
    assert "piiRedacted" not in out
    assert "redactionMetadata" not in out
