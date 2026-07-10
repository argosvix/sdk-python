"""Pricing table + cost calculation tests."""

from __future__ import annotations

import pytest

from argosvix.pricing import (
    PRICING,
    calculate_cost,
    calculate_cost_with_cache,
    normalize_model_name,
)


class TestNormalizeModelName:
    def test_returns_unchanged_when_no_slash(self) -> None:
        assert normalize_model_name("gpt-4o") == "gpt-4o"

    def test_strips_single_prefix(self) -> None:
        assert normalize_model_name("models/gemini-2.0-flash") == "gemini-2.0-flash"

    def test_strips_deep_resource_path(self) -> None:
        assert (
            normalize_model_name("publishers/google/models/gemini-2.0-flash")
            == "gemini-2.0-flash"
        )

    def test_strips_vertex_path(self) -> None:
        assert (
            normalize_model_name(
                "projects/p/locations/l/publishers/google/models/gemini-2.0-flash"
            )
            == "gemini-2.0-flash"
        )


class TestCalculateCost:
    def test_openai_gpt55_basic(self) -> None:
        cost = calculate_cost("openai", "gpt-5.5", 1000, 500)
        # input: 1000 / 1M * 5.0 = 0.005
        # output: 500 / 1M * 30.0 = 0.015 (verified against official pricing)
        # total: 0.02
        assert cost == pytest.approx(0.02, rel=1e-6)

    def test_longest_prefix_resolves_dated_ids(self) -> None:
        # "gpt-5.4-mini-..." resolves to "gpt-5.4-mini", not "gpt-5.4".
        cost = calculate_cost("openai", "gpt-5.4-mini-2026-01-15", 1_000_000, 1_000_000)
        assert cost == pytest.approx(0.75 + 4.5, rel=1e-6)

    def test_claude5_models_present(self) -> None:
        cost = calculate_cost("anthropic", "claude-fable-5", 1_000_000, 1_000_000)
        assert cost == pytest.approx(10.0 + 50.0, rel=1e-6)

    def test_anthropic_opus4(self) -> None:
        cost = calculate_cost("anthropic", "claude-opus-4", 10_000, 2000)
        # input: 10000 / 1M * 15.0 = 0.15
        # output: 2000 / 1M * 75.0 = 0.15
        # total: 0.30
        assert cost == pytest.approx(0.30, rel=1e-6)

    def test_unknown_provider_returns_zero(self) -> None:
        cost = calculate_cost("openai", "totally-fake-model-xyz", 1000, 1000)  # type: ignore[arg-type]
        assert cost == 0.0

    def test_normalized_model_name_lookup(self) -> None:
        cost = calculate_cost("gemini", "models/gemini-2.0-flash", 1_000_000, 1_000_000)
        # 1M input * 0.1 + 1M output * 0.4 = 0.1 + 0.4 = 0.5
        assert cost == pytest.approx(0.5, rel=1e-6)

    def test_prefix_match_handles_dated_model_ids(self) -> None:
        # "claude-3-5-sonnet" should match via prefix when an exact "..._20241022"
        # ID is not in the table (but we have the dated ID too, so use longest first).
        cost = calculate_cost("anthropic", "claude-3-5-sonnet-20241022", 1000, 500)
        assert cost > 0.0

    def test_zero_tokens_yields_zero_cost(self) -> None:
        assert calculate_cost("openai", "gpt-5.5", 0, 0) == 0.0


class TestPricingTable:
    def test_all_providers_present(self) -> None:
        assert set(PRICING.keys()) == {"openai", "anthropic", "gemini", "mistral"}

    def test_no_negative_prices(self) -> None:
        for provider, models in PRICING.items():
            for model, entry in models.items():
                assert entry["input_per_1m"] >= 0, f"{provider}/{model} input < 0"
                assert entry["output_per_1m"] >= 0, f"{provider}/{model} output < 0"


class TestCalculateCostWithCache:
    """Prompt caching: cost accounting for cached tokens, plus savings."""

    def test_no_cache_matches_calculate_cost(self) -> None:
        cost, savings = calculate_cost_with_cache("openai", "gpt-5.5", 1_000_000, 500_000)
        assert cost == pytest.approx(calculate_cost("openai", "gpt-5.5", 1_000_000, 500_000))
        assert savings == 0.0

    def test_openai_cached_read_50pct(self) -> None:
        # gpt-5.5 input $5/1M. 500k of 1M cached -> 500k*$5 + 500k*$5*0.5 = 3.75
        cost, savings = calculate_cost_with_cache(
            "openai", "gpt-5.5", 1_000_000, 0, 500_000, 0
        )
        assert cost == pytest.approx(3.75)
        assert savings == pytest.approx(1.25)

    def test_anthropic_read_and_write(self) -> None:
        # claude-opus-4-8 input $5/1M. Total input 1M = uncached 600k + read 300k + write 100k
        # 600k*$5 + 300k*$5*0.1 + 100k*$5*1.25 = 3.0 + 0.15 + 0.625 = 3.775
        cost, savings = calculate_cost_with_cache(
            "anthropic", "claude-opus-4-8", 1_000_000, 0, 300_000, 100_000
        )
        assert cost == pytest.approx(3.775)
        assert savings == pytest.approx(1.35)

    def test_unknown_model_returns_zero(self) -> None:
        with pytest.warns(UserWarning):
            cost, savings = calculate_cost_with_cache(
                "openai", "totally-fake", 1000, 0, 500, 0  # type: ignore[arg-type]
            )
        assert cost == 0.0
        assert savings == 0.0
