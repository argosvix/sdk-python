"""Argosvix Python SDK: AI agent observability for OpenAI / Anthropic / Gemini / Mistral,
plus the OpenAI-compatible providers (xAI Grok / Kimi / DeepSeek / Qwen / Meta Muse Spark).

Sync and async wrapping is supported for every provider (the OpenAI-compatible ones go
through the same OpenAI client wrapper and are told apart by base_url).
For the OpenAI Responses API, non-streaming calls are recorded (streaming calls go through the
gate only; recording streamed Responses API calls is not yet supported).

Quickstart:
    from openai import OpenAI
    from argosvix import wrap, ArgosvixConfig

    client = wrap(
        OpenAI(),
        ArgosvixConfig(
            api_key="argosvix_live_...",
            tags={"service": "my-app", "env": "prod"},
        ),
    )
    resp = client.chat.completions.create(
        model="gpt-5.5",
        messages=[{"role": "user", "content": "Hello"}],
    )
    # The call is automatically recorded (cost / tokens / latency / model) and
    # batched to https://ingest.argosvix.com/v1/ingest within 5 seconds.

Visit https://argosvix.com for dashboards + alerts.
"""

from argosvix._version import get_version
from argosvix.approvals import (
    ArgosvixApprovalError,
    get_approval,
    request_approval,
    wait_for_approval,
)
from argosvix.budget_gate import (
    ArgosvixBudgetExceededError,
    ArgosvixBudgetGateUnavailableError,
    ArgosvixPolicyViolationError,
    BudgetGate,
)
from argosvix.client import get_recorder, wrap
from argosvix.context import (
    TraceContext,
    get_ambient_prompt_tag,
    get_ambient_trace_context,
    observe,
    with_prompt,
    with_span,
    with_trace,
)
from argosvix.pricing import PRICING, calculate_cost
from argosvix.prompts import ArgosvixPromptError, ResolvedPrompt, resolve_prompt
from argosvix.recorder import Recorder
from argosvix.types import (
    ArgosvixConfig,
    ErrorDetails,
    LlmCallRecord,
    ObservationRecord,
    Provider,
    RequestMeta,
)

__version__ = get_version()

__all__ = [
    "ArgosvixApprovalError",
    "ArgosvixBudgetExceededError",
    "ArgosvixBudgetGateUnavailableError",
    "ArgosvixConfig",
    "ArgosvixPolicyViolationError",
    "ArgosvixPromptError",
    "BudgetGate",
    "ErrorDetails",
    "LlmCallRecord",
    "ObservationRecord",
    "PRICING",
    "Provider",
    "Recorder",
    "RequestMeta",
    "ResolvedPrompt",
    "TraceContext",
    "__version__",
    "calculate_cost",
    "get_ambient_prompt_tag",
    "get_ambient_trace_context",
    "get_approval",
    "get_recorder",
    "observe",
    "request_approval",
    "resolve_prompt",
    "wait_for_approval",
    "with_prompt",
    "with_span",
    "with_trace",
    "wrap",
]
