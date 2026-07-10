"""Gemini wrap tests (dummy classes; no google-genai install required)."""

from __future__ import annotations

from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


class FakeGeminiUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_token_count = prompt
        self.candidates_token_count = completion
        self.total_token_count = prompt + completion


class FakeGeminiResponse:
    def __init__(self, prompt: int, completion: int) -> None:
        self.usage_metadata = FakeGeminiUsage(prompt, completion)


class FakeGeminiModels:
    def generate_content(self, model: str, contents: Any, **_kwargs: Any) -> FakeGeminiResponse:
        return FakeGeminiResponse(prompt=200, completion=300)


class GenAI:
    """Fake google-genai client. Constructor name = GenAI → gemini provider."""

    def __init__(self) -> None:
        self.models = FakeGeminiModels()


def test_gemini_wrap_records_call_kwargs() -> None:
    client = GenAI()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test",
            flush_interval_ms=60_000,
        ),
    )
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents="hello",
    )
    assert resp.usage_metadata.total_token_count == 500
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "gemini"
    assert record.model == "gemini-2.5-flash"
    assert record.prompt_tokens == 200
    assert record.completion_tokens == 300
    assert record.total_tokens == 500
    # gemini-2.5-flash = 0.3 input + 2.5 output per 1M
    # cost: 200/1M * 0.3 + 300/1M * 2.5 = 0.00006 + 0.00075 = 0.00081
    assert abs(record.cost_usd - 0.00081) < 1e-6
    rec.close()


def test_gemini_wrap_normalizes_model_path() -> None:
    client = GenAI()
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000))
    client.models.generate_content(
        model="models/gemini-2.0-flash",
        contents="hi",
    )
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    # Pricing lookup auto-strips "models/" prefix → resolves to gemini-2.0-flash
    # Cost = 200/1M * 0.1 + 300/1M * 0.4 = 0.00002 + 0.00012 = 0.00014
    assert record.cost_usd > 0, "expected pricing to resolve via normalize_model_name"
    rec.close()
