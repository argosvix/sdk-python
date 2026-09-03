"""Argosvix SDK type definitions.

Mirrors `packages/sdk/src/types.ts` (the JS SDK) at the wire-format level. The
structures are intentionally kept aligned to maintain compatibility with the backend
(Cloudflare Workers + D1).

Design principles:
- Near-immutable dataclasses, serialized to JSON via to_dict().
- Optional types use the Python 3.10+ `T | None` syntax.
- No pydantic dependency (stdlib only, for a lightweight distribution).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

# xai / moonshot = OpenAI 互換 API 経由の実プロバイダー(2026-07-17、base_url 判別)
Provider = Literal[
    "openai", "anthropic", "gemini", "mistral", "xai", "moonshot", "deepseek", "alibaba", "meta"
]


@dataclass
class ArgosvixConfig:
    """Configuration for wrap()."""

    api_key: str | None = None
    """Argosvix API key used to authenticate ingest POSTs."""

    endpoint: str = "https://ingest.argosvix.com/v1/ingest"
    """Argosvix backend ingest endpoint."""

    tags: dict[str, str] = field(default_factory=dict)
    """Tags attached to every record (e.g. service / env / user_id)."""

    capture_user_id: bool = True
    """
    Whether to automatically propagate the provider's opaque end-user identifier
    (OpenAI: safety_identifier, Anthropic: metadata.user_id) into the ``userId`` tag.
    Default True. Apps that already pass these to the provider get per-user
    aggregation on the dashboard (/users) with zero configuration. OpenAI's legacy
    ``user`` field is excluded because it easily contains PII (pass an explicit
    ``tags["userId"]`` if needed). An explicit ``tags["userId"]`` takes precedence
    (it is never overwritten). Set False only to disable automatic capture.
    """

    capture_content: bool = False
    """
    Opt-in for plaintext capture of prompt / completion bodies. Default False. When
    True, successful non-streaming calls attach the prompt / completion bodies to the
    record. PII redaction is always applied before sending (emails / card numbers
    etc. are replaced with [REDACTED_*]). The server discards the bodies unless the
    account is on a Pro or higher plan and has given explicit consent in the
    dashboard (plaintext_storage_optin).
    """

    auto_context: bool = True
    """
    Automatic trace context propagation. Default True. Wrapped LLM calls inside
    ``with_trace()`` are automatically grouped into the same trace without an explicit
    trace_id, each with its own span_id. When False, the ambient context is ignored
    and traces are built only from explicit trace_ids, as before. Being
    contextvars-based, it follows both sync and async code.
    """

    disabled: bool = False
    """Disable record submission entirely (e.g. for local dev)."""

    flush_interval_ms: int = 5000
    """Buffer flush interval in milliseconds. Defaults to 5000."""

    buffer_max_size: int = 100
    """Maximum number of records held in-memory before auto-flush. Defaults to 100."""

    flush_retry_attempts: int = 2
    """
    Total flush() retry attempts including the initial try. Defaults to 2 (initial + 1 retry).
    5xx and network errors are retried; 4xx (client errors) are not.
    """

    provider: Provider | None = None
    """
    Explicit provider override. Use for composite or adapter clients where shape-based
    fingerprinting is ambiguous. Omit to let the SDK auto-detect.
    """

    trace_id: str | None = None
    """OTel-subset trace ID. Auto-attached to all records from this wrapped client."""

    span_id: str | None = None
    """OTel-subset span ID."""

    parent_span_id: str | None = None
    """OTel-subset parent span ID."""

    session_id: str | None = None
    """Session identifier (parity with the TS SDK's sessionId; sessionId on the wire)."""

    project_id: str | None = None
    """
    Project scope (parity with the TS SDK). When set, it is sent as the X-Project-Id
    header at ingest time and records are associated with that project. Per-project
    budget gates enforce the gate matching this project_id. When unset, records fall
    back to the account's default project (backward compatible).
    """

    budget_gate: bool = False
    """
    Opt-in for the runtime budget gate. When True, wrapped clients locally evaluate
    the monthly budget settings plus current-month spend from the backend
    /v1/gate/budget before each LLM call, raising ArgosvixBudgetExceededError to stop
    the call when the limit is exceeded. No-op for accounts with no gate configured.
    """

    policy_gate: bool = False
    """
    Opt-in for the runtime policy gate. When True, the backend's policy settings
    (model allowlist / PII block / secret block) are evaluated locally inside the SDK
    before each LLM call, raising ArgosvixPolicyViolationError to stop the call on a
    violation. Can be opted into independently of budget_gate; settings are retrieved
    through the same shared fetch (/v1/gate/config).
    """

    budget_gate_fail_closed: bool = False
    """
    Behavior while budget_gate is True but the gate settings have never been fetched
    from the backend. Default False (fail-open: calls pass). When True, every call is
    stopped with ArgosvixBudgetGateUnavailableError until a fetch succeeds.
    """

    policy_gate_fail_closed: bool = False
    """
    Opt-in for strict cold-start behavior of the policy gate. The backend's
    enforceMode (fail_closed) can only be determined by the SDK after a snapshot has
    been fetched once, so failures before the first fetch default to fail-open. When
    True, every call is stopped with ArgosvixBudgetGateUnavailableError until a fetch
    succeeds. Intended for policy-gate-only configurations (mirrors the TS SDK's
    policyGateFailClosed).
    """

    gate_endpoint: str | None = None
    """Override for the budget-gate settings endpoint (for self-hosting / tests)."""


@dataclass
class ErrorDetails:
    """Structured error info extracted from provider SDK errors."""

    status_code: int | None = None
    code: str | None = None
    type: str | None = None
    param: str | None = None
    retry_after: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.status_code is not None:
            out["statusCode"] = self.status_code
        if self.code is not None:
            out["code"] = self.code
        if self.type is not None:
            out["type"] = self.type
        if self.param is not None:
            out["param"] = self.param
        if self.retry_after is not None:
            out["retryAfter"] = self.retry_after
        return out


@dataclass
class RequestMeta:
    """Request payload overview. The full payload is intentionally NOT recorded."""

    messages_count: int | None = None
    temperature: float | None = None
    max_tokens: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.messages_count is not None:
            out["messagesCount"] = self.messages_count
        if self.temperature is not None:
            out["temperature"] = self.temperature
        if self.max_tokens is not None:
            out["maxTokens"] = self.max_tokens
        return out


@dataclass
class LlmCallRecord:
    """Wire-format record sent to ingest.argosvix.com/v1/ingest."""

    id: str
    provider: Provider
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: int
    timestamp: str  # ISO 8601 UTC
    tags: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    error_details: ErrorDetails | None = None
    request_meta: RequestMeta | None = None
    trace_id: str | None = None
    span_id: str | None = None
    parent_span_id: str | None = None
    session_id: str | None = None
    # capture_content opt-in surface: OpenAI chat tool calls (name + redacted arguments).
    tool_calls: list[dict[str, Any]] | None = None
    # Prompt caching: cached read/write tokens and savings (optional).
    cached_read_tokens: int | None = None
    cached_write_tokens: int | None = None
    cache_savings_usd: float | None = None
    # TTFT / specialized token counts (optional).
    ttft_ms: int | None = None
    reasoning_tokens: int | None = None
    audio_tokens: int | None = None
    # capture_content opt-in: plaintext prompt / completion bodies (PII redaction applied).
    prompt_body: str | None = None
    completion_body: str | None = None
    # Redaction audit fields (parity with the TS SDK): a boolean for whether PII was
    # masked when redacting bodies under capture_content, plus per-type counts and the
    # redactor (SDK version). Backing data for the backend's llm_calls.pii_redacted /
    # redaction_metadata columns.
    pii_redacted: bool | None = None
    redaction_metadata: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dict matching backend wire format (camelCase)."""
        out: dict[str, Any] = {
            "id": self.id,
            "provider": self.provider,
            "model": self.model,
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
            "totalTokens": self.total_tokens,
            "costUsd": self.cost_usd,
            "latencyMs": self.latency_ms,
            "timestamp": self.timestamp,
            "tags": self.tags,
        }
        if self.cached_read_tokens is not None:
            out["cachedReadTokens"] = self.cached_read_tokens
        if self.cached_write_tokens is not None:
            out["cachedWriteTokens"] = self.cached_write_tokens
        if self.cache_savings_usd is not None:
            out["cacheSavingsUsd"] = self.cache_savings_usd
        if self.ttft_ms is not None:
            out["ttftMs"] = self.ttft_ms
        if self.reasoning_tokens is not None:
            out["reasoningTokens"] = self.reasoning_tokens
        if self.audio_tokens is not None:
            out["audioTokens"] = self.audio_tokens
        if self.prompt_body is not None:
            out["promptBody"] = self.prompt_body
        if self.completion_body is not None:
            out["completionBody"] = self.completion_body
        if self.session_id is not None:
            out["sessionId"] = self.session_id
        if self.tool_calls is not None:
            out["toolCalls"] = self.tool_calls
        if self.pii_redacted is not None:
            out["piiRedacted"] = self.pii_redacted
        if self.redaction_metadata is not None:
            out["redactionMetadata"] = self.redaction_metadata
        if self.error is not None:
            out["error"] = self.error
        if self.error_details is not None:
            err = self.error_details.to_dict()
            if err:
                out["errorDetails"] = err
        if self.request_meta is not None:
            meta = self.request_meta.to_dict()
            if meta:
                out["requestMeta"] = meta
        if self.trace_id is not None:
            out["traceId"] = self.trace_id
        if self.span_id is not None:
            out["spanId"] = self.span_id
        if self.parent_span_id is not None:
            out["parentSpanId"] = self.parent_span_id
        return out


ObservationType = str  # "span" | "event" | "retrieval" | "tool" | "agent" | "chain"


@dataclass
class ObservationRecord:
    """Typed, nestable observation node (a non-LLM step). Emitted by with_span.

    Warning: metadata must contain only non-sensitive structured attributes
    (counts / sizes etc.; never raw content / PII).
    """

    id: str
    type: str
    trace_id: str
    span_id: str
    start_time: str  # ISO 8601 UTC
    parent_span_id: str | None = None
    name: str | None = None
    status: str | None = None  # "ok" | "error"
    end_time: str | None = None
    latency_ms: int | None = None
    error: str | None = None
    metadata: dict[str, object] | None = None
    tags: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to the backend wire format (camelCase)."""
        out: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "startTime": self.start_time,
        }
        if self.parent_span_id is not None:
            out["parentSpanId"] = self.parent_span_id
        if self.name is not None:
            out["name"] = self.name
        if self.status is not None:
            out["status"] = self.status
        if self.end_time is not None:
            out["endTime"] = self.end_time
        if self.latency_ms is not None:
            out["latencyMs"] = self.latency_ms
        if self.error is not None:
            out["error"] = self.error
        if self.metadata is not None:
            out["metadata"] = self.metadata
        if self.tags is not None:
            out["tags"] = self.tags
        return out
