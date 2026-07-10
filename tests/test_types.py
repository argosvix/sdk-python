"""Type definition + wire format tests."""

from __future__ import annotations

from argosvix.types import ArgosvixConfig, ErrorDetails, LlmCallRecord, RequestMeta


def test_config_defaults() -> None:
    cfg = ArgosvixConfig()
    assert cfg.api_key is None
    assert cfg.endpoint == "https://ingest.argosvix.com/v1/ingest"
    assert cfg.tags == {}
    assert cfg.disabled is False
    assert cfg.flush_interval_ms == 5000
    assert cfg.buffer_max_size == 100
    assert cfg.flush_retry_attempts == 2


def test_record_to_dict_minimal() -> None:
    rec = LlmCallRecord(
        id="call_abc",
        provider="openai",
        model="gpt-5.5",
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        cost_usd=0.001,
        latency_ms=234,
        timestamp="2026-05-29T10:00:00.000Z",
    )
    out = rec.to_dict()
    assert out == {
        "id": "call_abc",
        "provider": "openai",
        "model": "gpt-5.5",
        "promptTokens": 10,
        "completionTokens": 5,
        "totalTokens": 15,
        "costUsd": 0.001,
        "latencyMs": 234,
        "timestamp": "2026-05-29T10:00:00.000Z",
        "tags": {},
    }


def test_record_to_dict_full() -> None:
    rec = LlmCallRecord(
        id="call_xyz",
        provider="anthropic",
        model="claude-opus-4",
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
        cost_usd=0.02,
        latency_ms=500,
        timestamp="2026-05-29T10:00:00.000Z",
        tags={"service": "bot", "env": "prod"},
        error="rate limited",
        error_details=ErrorDetails(status_code=429, code="rate_limit", retry_after=30),
        request_meta=RequestMeta(messages_count=3, temperature=0.7, max_tokens=1000),
        trace_id="trace_001",
        span_id="span_002",
        parent_span_id="span_001",
    )
    out = rec.to_dict()
    assert out["tags"] == {"service": "bot", "env": "prod"}
    assert out["error"] == "rate limited"
    assert out["errorDetails"] == {"statusCode": 429, "code": "rate_limit", "retryAfter": 30}
    assert out["requestMeta"] == {"messagesCount": 3, "temperature": 0.7, "maxTokens": 1000}
    assert out["traceId"] == "trace_001"
    assert out["spanId"] == "span_002"
    assert out["parentSpanId"] == "span_001"


def test_error_details_to_dict_omits_none() -> None:
    err = ErrorDetails(status_code=500)
    assert err.to_dict() == {"statusCode": 500}


def test_request_meta_to_dict_omits_none() -> None:
    meta = RequestMeta(temperature=0.5)
    assert meta.to_dict() == {"temperature": 0.5}
