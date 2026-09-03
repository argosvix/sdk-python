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
        assert set(PRICING.keys()) == {"openai", "anthropic", "gemini", "mistral", "xai", "moonshot", "deepseek", "alibaba", "meta"}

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

    def test_openai_5x_cached_read_uses_per_model_price(self) -> None:
        # gpt-5.5 input $5/1M, cached input $0.50/1M (official, verified 2026-07-12).
        # 500k of 1M cached -> 500k*$5 + 500k*$0.5 = 2.75 / savings 500k*($5-$0.5)/1M = 2.25
        cost, savings = calculate_cost_with_cache(
            # ⚠ 閾値(272K)未満で測る。超えると入力 2 倍・出力 1.5 倍になる
            "openai", "gpt-5.5", 200_000, 0, 100_000, 0
        )
        assert cost == pytest.approx(0.55)
        assert savings == pytest.approx(0.45)

    def test_openai_4o_era_keeps_provider_ratio_50pct(self) -> None:
        # gpt-4o input $2.5/1M, no per-model cached price -> provider ratio 50%.
        cost, savings = calculate_cost_with_cache(
            "openai", "gpt-4o", 1_000_000, 0, 500_000, 0
        )
        assert cost == pytest.approx(1.875)
        assert savings == pytest.approx(0.625)

    def test_gpt56_family_per_model_cached_price(self) -> None:
        sol_cost, _ = calculate_cost_with_cache(
            # ⚠ 閾値(272K)未満で測る
            "openai", "gpt-5.6-sol", 100_000, 0, 100_000, 0
        )
        assert sol_cost == pytest.approx(0.04)  # fully cached = $0.4/1M の 10 万ぶん(2026-08-23 値下げ後)
        luna_cost, _ = calculate_cost_with_cache(
            "openai", "gpt-5.6-luna", 100_000, 0, 100_000, 0
        )
        # luna は 2026-07-30 の値下げ後(cached $0.02/1M)
        assert luna_cost == pytest.approx(0.002)

    def test_claude_fable_5_1_cached_read_is_2_5pct(self) -> None:
        # Fable 5.1 / Mythos 5.1(2026-09-01)はキャッシュ読みだけ $0.25/1M = 入力の 0.025 倍。
        # 提供元一律の 0.1 倍では表せないので per-model の値が勝つことを固定する。
        # 100 万トークン全部キャッシュ読み → $0.25(Fable 5 なら $1.00)
        cost, savings = calculate_cost_with_cache(
            "anthropic", "claude-fable-5-1", 1_000_000, 0, 1_000_000, 0
        )
        assert cost == pytest.approx(0.25)
        assert savings == pytest.approx(9.75)
        old_cost, _ = calculate_cost_with_cache(
            "anthropic", "claude-fable-5", 1_000_000, 0, 1_000_000, 0
        )
        assert old_cost == pytest.approx(1.0)
        # 日付つき派生は短い claude-fable-5 ではなく 5-1 側に解決する
        dated, _ = calculate_cost_with_cache(
            "anthropic", "claude-fable-5-1-20260901", 1_000_000, 0, 1_000_000, 0
        )
        assert dated == pytest.approx(0.25)
        # キャッシュ書き込みは提供元一律の 1.25 倍のまま
        write_cost, _ = calculate_cost_with_cache(
            "anthropic", "claude-mythos-5-1", 1_000_000, 0, 0, 1_000_000
        )
        assert write_cost == pytest.approx(12.5)

    def test_moonshot_kimi_k3_cached_price(self) -> None:
        # $3/1M input, $15/1M output, $0.3/1M cached input
        # (platform.kimi.ai/docs/pricing/chat-k3 で 2026-07-17 照合)
        cost, savings = calculate_cost_with_cache(
            "openai", "kimi-k3", 1_000_000, 1_000_000, 500_000, 0
        )
        assert cost == pytest.approx(1.5 + 0.15 + 15.0)
        assert savings == pytest.approx(1.35)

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


def test_claude_sonnet_5_price_is_permanent() -> None:
    """Sonnet 5 の $2/$10 は導入価格として告知されたが、2026-09-01 予定だった $3/$15 への
    改定は公式に撤回され恒久の標準価格になった(pricing ページの注記、2026-09-02 照合)。
    旧テストは日付で期待値を切り替える時限式で、TS 側は 2026-09-01 に固定値へ戻した
    (f6521b1f)が Python 側が取り残され翌日に発火した。日付に依存しない固定期待値にする。"""
    from argosvix.pricing import PRICING

    entry = PRICING["anthropic"]["claude-sonnet-5"]
    assert entry["input_per_1m"] == 2.0
    assert entry["output_per_1m"] == 10.0


def test_gemini_3_8_flash_intro_price_reminder() -> None:
    """Gemini 3.8 Flash の $0.75/$3.75 は 2026-12-31 までの導入価格で、公式表記は
    "$0.75 through December 31, 2026. $1.50 starting January 1, 2027."(出力 $3.75 → $7.50、
    2026-09-03 照合)。2027-01-01 UTC を過ぎたら単価表(pricing.ts が正、本ファイルは生成物)
    を $1.50/$7.50 に更新する。TS 側(pricing.test.ts)と同型の時限式で、片方だけ直して
    もう片方が取り残される事故(Sonnet 5 の f6521b1f)を両側で知らせる。"""
    import time

    from argosvix.pricing import PRICING

    entry = PRICING["gemini"]["gemini-3.8-flash"]
    if time.time() >= 1798761600:  # 2027-01-01T00:00:00Z
        assert entry["input_per_1m"] == 1.5
        assert entry["output_per_1m"] == 7.5
    else:
        assert entry["input_per_1m"] == 0.75
        assert entry["output_per_1m"] == 3.75


def test_gemini_3_8_flash_pricing_and_strict_prefix() -> None:
    """Gemini 3.8 Flash(2026-09-02 API 提供開始)の単価 + キャッシュ読み + 厳格 prefix。
    キャッシュ読みは提供元一律の倍率 0.1(= $0.075)で、per-model の値は持たない。"""
    assert calculate_cost("gemini", "gemini-3.8-flash", 1_000_000, 1_000_000) == 4.5
    # 3.5 Flash($1.50/$9.00)の半額以下
    assert calculate_cost("gemini", "gemini-3.5-flash", 1_000_000, 1_000_000) == 10.5
    # 全部キャッシュ読み: 1M * 0.75 * 0.1 = 0.075、節約は 0.675
    cost, savings = calculate_cost_with_cache(
        "gemini", "gemini-3.8-flash", 1_000_000, 0, 1_000_000, 0
    )
    assert cost == pytest.approx(0.075)
    assert savings == pytest.approx(0.675)
    # 日付つき派生は解決、feature 派生(-cyber は公開単価なし)は fail-closed
    assert calculate_cost("gemini", "gemini-3.8-flash-001", 1_000_000, 1_000_000) == 4.5
    assert calculate_cost("gemini", "gemini-3.8-flash-cyber", 1_000_000, 1_000_000) == 0


def test_claude_opus_5_pricing_and_strict_prefix():
    """Opus 5(2026-07-24)の単価 + 厳格 prefix。publish ゲートの SHIP_BLOCKER 回帰。

    素の startswith だと feature 派生(-audio-preview 等)まで base 単価で
    課金され実コストと乖離する。key + "-" + 数字のみ許可する。
    """
    assert calculate_cost("anthropic", "claude-opus-5", 1_000_000, 100_000) == 7.5
    assert calculate_cost("anthropic", "claude-opus-5-20260724", 1_000_000, 100_000) == 7.5
    # feature 派生は未知扱い = 0(fail-closed)
    assert calculate_cost("anthropic", "claude-opus-5-audio-preview", 1_000_000, 100_000) == 0
    # 既存モデルを巻き込まない
    assert calculate_cost("anthropic", "claude-opus-4-8", 1_000_000, 100_000) == 7.5
    # 隣接 key の版番号くっつきは fail-closed(存在しない 4-80 が旧 opus-4 の
    # $15/$75 に吸われて過大課金になる穴。backend と同じ期待値)
    assert calculate_cost("anthropic", "claude-opus-4-80", 1_000_000, 100_000) == 0
    assert calculate_cost("anthropic", "claude-opus-4-800", 1_000_000, 100_000) == 0
    # 実在の旧世代は従来どおり解決する
    assert calculate_cost("anthropic", "claude-opus-4", 1_000_000, 100_000) == 22.5


def test_xai_latest_alias_resolves_to_same_family() -> None:
    """「-latest」の別名を剥がして同じ系列の単価で計算する(TS SDK と同じ規則)。"""
    base = calculate_cost("xai", "grok-4.3", 100_000, 100_000)
    alias = calculate_cost("xai", "grok-4.3-latest", 100_000, 100_000)
    assert abs(alias - base) < 1e-12
    assert abs(alias - 0.375) < 1e-9


def test_xai_official_aliases_never_price_at_zero() -> None:
    """公式の各モデルページに載っている別名が、どれも 0 円に落ちないこと。

    ⚠ grok-latest は「最新版だから 4.5」と推測して間違えた。実際は 4.3 の別名。
    grok-build-latest は剥がすと表に無い名前になるので明示が要る。
    """
    # 🔴 別名は「どのモデルのページに載っているか」で決まる。名前の形で判断しない。
    #    grok-build-latest は 4.5 のページに載っている(grok-build-0.1 ではない)。
    #    grok-build-0.1 の別名は grok-code-fast-*。
    pairs = [
        ("grok-latest", "grok-4.3"),
        ("grok-4.3-latest", "grok-4.3"),
        ("grok-4.5-latest", "grok-4.5"),
        ("grok-build-latest", "grok-4.5"),
        ("grok-code-fast-1", "grok-build-0.1"),
        ("grok-code-fast", "grok-build-0.1"),
        ("grok-code-fast-1-0825", "grok-build-0.1"),
    ]
    for alias, target in pairs:
        a = calculate_cost("xai", alias, 100_000, 100_000)
        t = calculate_cost("xai", target, 100_000, 100_000)
        assert a > 0, alias
        assert abs(a - t) < 1e-12, alias


def test_xai_cached_input_uses_the_cached_rate() -> None:
    """キャッシュ済み入力を通常入力の単価で課金しない(公式は $0.20/M)。"""
    # ⚠ 閾値(20 万)未満で測る。超えると段階が上がって別の話になる
    cost_usd, cache_savings_usd = calculate_cost_with_cache(
        "xai", "grok-4.3", 100_000, 0, 50_000, 0
    )
    assert abs(cost_usd - (0.0625 + 0.01)) < 1e-9
    assert cache_savings_usd > 0


def test_xai_420_alias_family_is_complete_and_uniform() -> None:
    """4.20 系の別名 27 件が全部そろっていて、どれも同じ単価になること。

    公式は 3 ページに分けて別名を載せている(reasoning / non-reasoning /
    multi-agent)。1 ページだけ見ると取りこぼす。TS SDK と同じ内訳。
    """
    from argosvix.pricing import PRICING

    family = [k for k in PRICING["xai"] if k.startswith("grok-4.20")]
    assert len(family) == 32, sorted(family)
    for k in family:
        assert abs(calculate_cost("xai", k, 100_000, 100_000) - 0.375) < 1e-9, k


def test_long_context_tier_applies_to_every_token() -> None:
    """閾値に到達したら、その要求の全トークンが高い方になる(超えた分だけではない)。

    TS SDK / backend と同じ数字になること。ここがずれると client と server で
    値が食い違う。
    """
    # grok-4.3、プロンプト 25 万・出力 5 万 = 0.625 + 0.25
    assert abs(calculate_cost("xai", "grok-4.3", 250_000, 50_000) - 0.875) < 1e-9
    # 境界ちょうども高い方(reaches = 到達)
    assert abs(calculate_cost("xai", "grok-4.3", 200_000, 0) - 0.5) < 1e-9
    assert abs(calculate_cost("xai", "grok-4.3", 199_999, 0) - 0.249999) < 1e-6


def test_tier_boundaries_differ_per_vendor() -> None:
    """提供元ごとに境界が違う。TS SDK と同じ数字になること。

    - xAI: 「到達したら」= 200,000 ちょうどが高い方
    - Gemini / OpenAI: 「超えたら」= その値ちょうどはまだ低い方
    """
    assert abs(calculate_cost("xai", "grok-4.3", 200_000, 0) - 0.5) < 1e-9
    assert abs(calculate_cost("gemini", "gemini-2.5-pro", 200_000, 0) - 0.25) < 1e-9
    assert abs(calculate_cost("gemini", "gemini-2.5-pro", 200_001, 0) - 0.500003) < 1e-5
    assert abs(calculate_cost("openai", "gpt-5.5", 272_000, 0) - 1.36) < 1e-9
    assert abs(calculate_cost("openai", "gpt-5.5", 272_001, 0) - 2.72001) < 1e-5
    # 出力は 1.5 倍(2 倍ではない)
    assert abs(calculate_cost("openai", "gpt-5.5", 300_000, 1_000_000) - 48.0) < 1e-6


def test_every_tiered_vendor_key_has_a_tier() -> None:
    """段階を持つ提供元では、**全キー**が段階を持つこと。

    ⚠ 2026-07-26: 複数行で書いたエントリだけ正規表現から漏れ、4 キーに段階が
    入っていなかった。TS SDK と値が食い違い、予算ゲートが半額で通る状態だった。
    「1 件ずつ目で見る」で防げる類ではないので機械で守る。
    """
    from argosvix.pricing import PRICING

    for provider in ("xai",):
        missing = [k for k, v in PRICING[provider].items() if "long_context" not in v]
        assert missing == [], f"{provider}: 段階が無いキー {missing}"
    # 後方互換ブロックの grok も同じ
    fallback = [
        k
        for k, v in PRICING["openai"].items()
        if k.startswith("grok-") and "long_context" not in v
    ]
    assert fallback == [], f"openai 後方互換: 段階が無いキー {fallback}"


class TestCachedTokenClamp:
    """キャッシュ数がプロンプト数を超えたとき(2026-07-27 の publish 前レビュー)。"""

    def test_cached_read_is_clamped_to_prompt(self) -> None:
        # 提供元がプロンプトより大きいキャッシュ数を返すことがある。頭打ちが無いと、
        # すでに数えたぶんの上に追加で課金されて金額が静かに大きく出る。
        normal = calculate_cost_with_cache("xai", "grok-4.3", 100_000, 0, 100_000, 0)
        inflated = calculate_cost_with_cache("xai", "grok-4.3", 100_000, 0, 999_999, 0)
        assert inflated[0] == normal[0]

    def test_read_plus_write_does_not_exceed_prompt(self) -> None:
        both = calculate_cost_with_cache("anthropic", "claude-sonnet-4-5", 1_000, 0, 800, 800)
        capped = calculate_cost_with_cache("anthropic", "claude-sonnet-4-5", 1_000, 0, 800, 200)
        assert both[0] == capped[0]

    def test_negative_prompt_does_not_go_negative(self) -> None:
        cost, _ = calculate_cost_with_cache("openai", "gpt-5.5", -100, 0, 50, 0)
        assert cost >= 0


class TestRoundingMatchesJavaScript:
    """丸めは TypeScript 版と同じ向きにする(2026-07-27)。"""

    def test_half_rounds_away_from_zero_not_to_even(self) -> None:
        # ⚠ 組み込みの round は銀行家丸め(ちょうど半分は偶数側)で、JavaScript の
        # Math.round(半分は切り上げ)と食い違う。同じ呼び出しなのに、どちらの SDK で
        # 送ったかで金額がずれる状態だった。
        from argosvix.pricing import _round_usd

        assert _round_usd(0.0001125) == 0.000113  # 組み込み round なら 0.000112
        assert round(0.0001125, 6) == 0.000112  # 食い違う相手を明示しておく

    def test_known_divergence_case_now_matches_ts(self) -> None:
        # 2026-07-27 に実測で食い違った 4 点のうちの 1 つ。TS 版は 0.000113 を返す。
        _, savings = calculate_cost_with_cache("gemini", "gemini-1.5-pro", 1_000, 500, 100, 50)
        assert savings == 0.000113


class TestMalformedProviderValues:
    """提供元が壊れた値を返したとき(2026-07-27 の round 7)。"""

    def test_non_numeric_cached_does_not_raise(self) -> None:
        # 以前は TypeError で落ちていた。TS 側は NaN を返していて、同じ入力で挙動が
        # 割れていた。どちらも 0 として扱う規則に揃えた。
        cost, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 100, "abc", 0)  # type: ignore[arg-type]
        assert cost > 0

    def test_nan_prompt_does_not_pick_cheaper_tier(self) -> None:
        cost, _ = calculate_cost_with_cache("openai", "gpt-5.5", float("nan"), 0, 0, 0)
        assert cost == 0

    def test_negative_completion_is_not_negative(self) -> None:
        cost, _ = calculate_cost_with_cache("openai", "gpt-5.5", 0, -1000, 0, 0)
        assert cost == 0

    def test_infinite_cached_is_treated_as_zero(self) -> None:
        broken, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 100, float("inf"), 0)
        plain, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 100, 0, 0)
        assert broken == plain

    def test_calculate_cost_shares_the_same_rules(self) -> None:
        # キャッシュ無しの経路が別実装だったせいで、負のトークン数で -0.000001 を
        # 返していた(TS は 0)。キャッシュ版に委ねて 1 本にした。
        assert calculate_cost("mistral", "mistral-large-latest", -1, 0) == 0.0


class TestNumericStringTokens:
    """トークン数の文字列(2026-07-27 の round 8)。

    🔴 round 7 で「3 実装で規則を揃えた」と書いたが、実際は文字列で割れていた。
    Python の float は "1000" を通し、TS は 0 にしていた。同じ応答で金額が変わる。
    """

    def test_numeric_string_is_accepted(self) -> None:
        as_str, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, "500", 0)  # type: ignore[arg-type]
        as_num, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 500, 0)
        assert as_str == as_num

    def test_surrounding_spaces_ignored(self) -> None:
        a, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, " 500 ", 0)  # type: ignore[arg-type]
        b, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 500, 0)
        assert a == b

    def test_language_specific_forms_are_rejected(self) -> None:
        # float は "1_000" を 1000 にし、JavaScript の Number は "0x10" を 16 にする。
        # どちらも相手側では別の答えになるので、両方とも 0 として扱う。
        plain, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 0, 0)
        for v in ("0x10", "1_000", "1e3", "abc", ""):
            got, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, v, 0)  # type: ignore[arg-type]
            assert got == plain, v

    def test_bool_is_not_a_token_count(self) -> None:
        # bool は int の一種なので、明示的に外さないと True が 1 トークンとして通る。
        plain, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 0, 0)
        got, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, True, 0)  # type: ignore[arg-type]
        assert got == plain


class TestUnicodeDigitStrings:
    """全角の数字・空白(2026-07-27 の round 9)。"""

    def test_fullwidth_digits_are_not_token_counts(self) -> None:
        # ⚠ Python の \d は全角数字も拾うが、JavaScript の \d は ASCII だけ。限定しないと
        #    "１２３" が Python では 123 として計算され、TS では無視されて金額が割れる。
        plain, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 0, 0)
        got, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, "１２３", 0)  # type: ignore[arg-type]
        assert got == plain

    def test_fullwidth_space_around_ascii_digits_is_allowed(self) -> None:
        # 全角空白は JavaScript の \s も拾うので、こちらは意図的に許している。
        a, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, "500　", 0)  # type: ignore[arg-type]
        b, _ = calculate_cost_with_cache("openai", "gpt-5.5", 1000, 0, 500, 0)
        assert a == b
