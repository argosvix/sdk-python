"""USD pricing per 1M tokens. Mirrors packages/sdk/src/pricing.ts.

Sourced from each provider's official pricing page. Prices fluctuate quarterly
— re-verify before any production launch.

Sources (verified 2026-06-12):
- OpenAI:    https://developers.openai.com/api/docs/pricing
- Anthropic: https://platform.claude.com/docs/en/docs/about-claude/pricing
- Google:    https://ai.google.dev/gemini-api/docs/pricing
- Mistral:   https://docs.mistral.ai/getting-started/models/
"""

from __future__ import annotations

import warnings
from typing import TypedDict

from argosvix.types import Provider


class PricingEntry(TypedDict):
    input_per_1m: float
    output_per_1m: float


PRICING: dict[Provider, dict[str, PricingEntry]] = {
    "openai": {
        "gpt-5.5": {"input_per_1m": 5.0, "output_per_1m": 30.0},
        # xAI Grok (via the OpenAI-compatible API, so it arrives with provider "openai")
        "grok-4.5": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "gpt-5.4": {"input_per_1m": 2.5, "output_per_1m": 15.0},
        "gpt-5.4-mini": {"input_per_1m": 0.75, "output_per_1m": 4.5},
        "gpt-5.4-nano": {"input_per_1m": 0.2, "output_per_1m": 1.25},
        "gpt-5.3-codex": {"input_per_1m": 1.75, "output_per_1m": 14.0},
        "gpt-5-mini": {"input_per_1m": 0.15, "output_per_1m": 0.6},
        "gpt-5-nano": {"input_per_1m": 0.05, "output_per_1m": 0.2},
        "gpt-4o": {"input_per_1m": 2.5, "output_per_1m": 10.0},
        "gpt-4o-mini": {"input_per_1m": 0.15, "output_per_1m": 0.6},
        "o1": {"input_per_1m": 15.0, "output_per_1m": 60.0},
        "o1-mini": {"input_per_1m": 3.0, "output_per_1m": 12.0},
    },
    "anthropic": {
        "claude-fable-5": {"input_per_1m": 10.0, "output_per_1m": 50.0},
        "claude-mythos-5": {"input_per_1m": 10.0, "output_per_1m": 50.0},
        "claude-opus-4-8": {"input_per_1m": 5.0, "output_per_1m": 25.0},
        "claude-opus-4-7": {"input_per_1m": 5.0, "output_per_1m": 25.0},
        "claude-opus-4-6": {"input_per_1m": 5.0, "output_per_1m": 25.0},
        "claude-opus-4-5": {"input_per_1m": 5.0, "output_per_1m": 25.0},
        "claude-sonnet-4-6": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-sonnet-4-5": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-haiku-4-5": {"input_per_1m": 1.0, "output_per_1m": 5.0},
        "claude-opus-4-1-20250805": {"input_per_1m": 15.0, "output_per_1m": 75.0},
        "claude-opus-4-1": {"input_per_1m": 15.0, "output_per_1m": 75.0},
        "claude-opus-4-20250514": {"input_per_1m": 15.0, "output_per_1m": 75.0},
        "claude-opus-4": {"input_per_1m": 15.0, "output_per_1m": 75.0},
        "claude-sonnet-4-20250514": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-sonnet-4": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-3-5-sonnet-latest": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-3-5-sonnet-20241022": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-3-5-sonnet": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-3-5-haiku-latest": {"input_per_1m": 0.8, "output_per_1m": 4.0},
        "claude-3-5-haiku-20241022": {"input_per_1m": 0.8, "output_per_1m": 4.0},
        "claude-3-5-haiku": {"input_per_1m": 0.8, "output_per_1m": 4.0},
        "claude-3-opus": {"input_per_1m": 15.0, "output_per_1m": 75.0},
        "claude-3-sonnet": {"input_per_1m": 3.0, "output_per_1m": 15.0},
        "claude-3-haiku": {"input_per_1m": 0.25, "output_per_1m": 1.25},
    },
    "gemini": {
        "gemini-3.5-flash": {"input_per_1m": 1.5, "output_per_1m": 9.0},
        "gemini-3.1-pro": {"input_per_1m": 2.0, "output_per_1m": 12.0},
        "gemini-3-flash": {"input_per_1m": 0.5, "output_per_1m": 3.0},
        "gemini-2.5-pro": {"input_per_1m": 1.25, "output_per_1m": 10.0},
        "gemini-2.5-flash": {"input_per_1m": 0.3, "output_per_1m": 2.5},
        "gemini-2.0-flash": {"input_per_1m": 0.1, "output_per_1m": 0.4},
        "gemini-2.0-pro": {"input_per_1m": 1.25, "output_per_1m": 5.0},
        "gemini-1.5-pro": {"input_per_1m": 1.25, "output_per_1m": 5.0},
        "gemini-1.5-flash": {"input_per_1m": 0.075, "output_per_1m": 0.3},
    },
    "mistral": {
        "mistral-large-latest": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "mistral-medium-latest": {"input_per_1m": 2.7, "output_per_1m": 8.1},
        "mistral-small-latest": {"input_per_1m": 0.2, "output_per_1m": 0.6},
        "ministral-8b-latest": {"input_per_1m": 0.1, "output_per_1m": 0.1},
        "ministral-3b-latest": {"input_per_1m": 0.04, "output_per_1m": 0.04},
        "pixtral-large-latest": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "codestral-latest": {"input_per_1m": 0.2, "output_per_1m": 0.6},
        "open-mistral-nemo": {"input_per_1m": 0.15, "output_per_1m": 0.15},
        "open-mixtral-8x7b": {"input_per_1m": 0.7, "output_per_1m": 0.7},
        "open-mixtral-8x22b": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "mistral-large": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "mistral-small": {"input_per_1m": 0.2, "output_per_1m": 0.6},
        "mistral-medium": {"input_per_1m": 2.7, "output_per_1m": 8.1},
        "ministral-8b": {"input_per_1m": 0.1, "output_per_1m": 0.1},
        "ministral-3b": {"input_per_1m": 0.04, "output_per_1m": 0.04},
        "pixtral-large": {"input_per_1m": 2.0, "output_per_1m": 6.0},
        "codestral": {"input_per_1m": 0.2, "output_per_1m": 0.6},
    },
}


# Prompt-caching price multipliers per provider (ratio relative to the normal input rate).
# read = cache reuse (discounted); write = cache write (Anthropic charges a premium).
# Verified against official pricing pages (2026-06-27): OpenAI 50%; Anthropic read 10%,
# write 125% (5-minute TTL default; the 1-hour TTL is 200%, but since usage has no
# breakdown column it is billed at 125% here); Gemini 10% (revised from 25% to 10%);
# Mistral none.
# Mirrors CACHE_MULTIPLIERS in packages/sdk/src/pricing.ts.
CACHE_MULTIPLIERS: dict[Provider, dict[str, float]] = {
    "openai": {"read": 0.5, "write": 1.0},
    "anthropic": {"read": 0.1, "write": 1.25},
    "gemini": {"read": 0.1, "write": 1.0},
    "mistral": {"read": 1.0, "write": 1.0},
}


_warned_unknown_models: set[str] = set()


def normalize_model_name(model: str) -> str:
    """Strip resource-path prefixes so PRICING lookup succeeds.

    Examples:
        "models/gemini-2.0-flash" -> "gemini-2.0-flash"
        "publishers/google/models/gemini-2.0-flash" -> "gemini-2.0-flash"
        "tunedModels/abc-123" -> "abc-123" (unknown model -> warn + 0)
    """
    if "/" not in model:
        return model
    return model.rsplit("/", 1)[-1]


def _match_pricing_entry(
    provider_pricing: dict[str, PricingEntry], normalized: str
) -> PricingEntry | None:
    """Exact match first, then longest-prefix match (e.g. "gpt-4o-2024-..." -> "gpt-4o")."""
    if normalized in provider_pricing:
        return provider_pricing[normalized]
    # longest-prefix match: sort keys by length desc and pick first prefix match
    for key in sorted(provider_pricing.keys(), key=len, reverse=True):
        if normalized.startswith(key):
            return provider_pricing[key]
    return None


def _warn_once_unknown(key: str, message: str) -> None:
    if key in _warned_unknown_models:
        return
    _warned_unknown_models.add(key)
    warnings.warn(
        f"[argosvix] {message} — pricing returned 0. Cost for this model will not be "
        "tracked until the SDK's pricing table is updated. Check for a newer argosvix release.",
        stacklevel=3,
    )


def calculate_cost(
    provider: Provider, model: str, prompt_tokens: int, completion_tokens: int
) -> float:
    """Calculate USD cost for a single LLM call.

    Unknown models return 0 — preferring an explicit zero over a guessed under-estimate.
    """
    provider_pricing = PRICING.get(provider)
    if provider_pricing is None:
        _warn_once_unknown(f"{provider}:{model}", f'unknown provider "{provider}"')
        return 0.0

    normalized = normalize_model_name(model)
    entry = _match_pricing_entry(provider_pricing, normalized)
    if entry is None:
        _warn_once_unknown(
            f"{provider}:{model}", f'unknown {provider} model "{model}"'
        )
        return 0.0

    input_cost = (prompt_tokens / 1_000_000) * entry["input_per_1m"]
    output_cost = (completion_tokens / 1_000_000) * entry["output_per_1m"]
    # round to 6 decimal places
    return round(input_cost + output_cost, 6)


def calculate_cost_with_cache(
    provider: Provider,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_read_tokens: int = 0,
    cached_write_tokens: int = 0,
) -> tuple[float, float]:
    """Calculate USD cost accounting for prompt caching.

    ``prompt_tokens`` is the provider's total input (cached read/write included).
    Cached read tokens bill at a discount and cached write tokens may bill at a
    premium (Anthropic). Returns ``(cost_usd, cache_savings_usd)`` where savings
    is the delta versus billing every input token at the normal input rate.
    Unknown models return ``(0.0, 0.0)``.
    """
    provider_pricing = PRICING.get(provider)
    if provider_pricing is None:
        _warn_once_unknown(f"{provider}:{model}", f'unknown provider "{provider}"')
        return (0.0, 0.0)

    normalized = normalize_model_name(model)
    entry = _match_pricing_entry(provider_pricing, normalized)
    if entry is None:
        _warn_once_unknown(f"{provider}:{model}", f'unknown {provider} model "{model}"')
        return (0.0, 0.0)

    mult = CACHE_MULTIPLIERS.get(provider, {"read": 1.0, "write": 1.0})
    read = max(0, cached_read_tokens)
    write = max(0, cached_write_tokens)
    uncached = max(0, prompt_tokens - read - write)
    in_rate = entry["input_per_1m"] / 1_000_000
    input_cost = (
        uncached * in_rate
        + read * in_rate * mult["read"]
        + write * in_rate * mult["write"]
    )
    output_cost = (completion_tokens / 1_000_000) * entry["output_per_1m"]
    cache_savings = read * in_rate * (1 - mult["read"])
    return (round(input_cost + output_cost, 6), round(cache_savings, 6))
