"""USD pricing per 1M tokens. Mirrors packages/sdk/src/pricing.ts.

Sourced from each provider's official pricing page. Prices fluctuate quarterly
— re-verify before any production launch.

Sources (base snapshot 2026-06-12; per-provider re-verification dates are
noted inline — OpenAI 2026-07-12, Mistral 2026-07-13):
- OpenAI:    https://developers.openai.com/api/docs/pricing
- Anthropic: https://platform.claude.com/docs/en/docs/about-claude/pricing
- Google:    https://ai.google.dev/gemini-api/docs/pricing
- Mistral:   https://mistral.ai/pricing/api
"""

from __future__ import annotations

import math
import re
import warnings
from typing import NotRequired, TypedDict, cast

from argosvix._pricing_table import GENERATED_PRICING
from argosvix.types import Provider


class PricingEntry(TypedDict):
    input_per_1m: float
    output_per_1m: float
    # Per-model cached (read) input price, when the provider publishes one that
    # differs from the provider-wide multiplier (OpenAI 5.x models read at 10%
    # of input while 4o-era models read at 50%). Absent = provider ratio applies.
    cached_input_per_1m: NotRequired[float]
    # 長文脈の段階単価。⚠ プロンプトが閾値に**到達**したら、その要求の全トークンが
    # 高い方になる(超えた分だけではない)。TS SDK / backend と同じ規則。
    long_context: NotRequired["LongContextTier"]


class LongContextTier(TypedDict):
    threshold_prompt_tokens: int
    input_per_1m: float
    output_per_1m: float
    cached_input_per_1m: NotRequired[float]


#: 単価表。⚠ **このファイルでは持たない。**
#:
#: TypeScript SDK の表(packages/sdk/src/pricing.ts)から生成した値をそのまま使う。
#: 手で 3 つの表を保っていた結果、publish 前レビューの 11 ラウンドで段階単価・
#: キー集合・一致規則が繰り返し割れた。答え合わせファイルで縛ってはいたが、あれは
#: 「同じ額を返すか」しか見ず、余計なモデルを持っていても気づけなかった。
#:
#: 単価を変えるときは TypeScript 側の表を直して `npm run gen:pricing` で作り直す。
PRICING: dict[Provider, dict[str, PricingEntry]] = cast(
    "dict[Provider, dict[str, PricingEntry]]", GENERATED_PRICING
)


# Prompt-caching price multipliers per provider (ratio relative to the normal input rate).
# read = cache reuse (discounted); write = cache write (Anthropic charges a premium).
# Verified against official pricing pages (2026-06-27): OpenAI 4o-era 50% (5.x models
# publish per-model cached prices at 10% of input, carried on each entry's
# cached_input_per_1m, verified 2026-07-12; GPT-5.6 also lists cache writes at 125%,
# but OpenAI usage does not report cache-write tokens, so no write cost can be
# computed until the API exposes them); Anthropic read 10%,
# write 125% (5-minute TTL default; the 1-hour TTL is 200%, but since usage has no
# breakdown column it is billed at 125% here); Gemini 10% (revised from 25% to 10%);
# Mistral none.
# Mirrors CACHE_MULTIPLIERS in packages/sdk/src/pricing.ts.
CACHE_MULTIPLIERS: dict[Provider, dict[str, float]] = {
    "openai": {"read": 0.5, "write": 1.0},
    "anthropic": {"read": 0.1, "write": 1.25},
    "gemini": {"read": 0.1, "write": 1.0},
    "mistral": {"read": 1.0, "write": 1.0},
    # xai / moonshot は per-model の cached_input_per_1m を優先。write キャッシュの公表なし = 1.0
    "xai": {"read": 1.0, "write": 1.0},
    "moonshot": {"read": 1.0, "write": 1.0},
    # deepseek も per-model の cached_input_per_1m(公式のキャッシュヒット単価)を持つ
    "deepseek": {"read": 1.0, "write": 1.0},
    "alibaba": {"read": 1.0, "write": 1.0},
    # meta(Muse Spark)も per-model(標準 0.12 / contributor 0.02 で比率が違う)
    "meta": {"read": 1.0, "write": 1.0},
}


_warned_unknown_models: set[str] = set()


#: JavaScript の \s と同じ空白の集合(ECMAScript の WhiteSpace + LineTerminator)。
#: Python の \s は U+001C〜001F(ファイル・レコード区切り)も含むが JavaScript は
#: 含まない。そこを揃えないと、正規表現を通ったあとで float() が ValueError を投げ、
#: 呼び出しごと落ちる(2026-07-27 round 10 で実測)。
_JS_SPACE = "\t\n\x0b\x0c\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
#: strip() に渡す用。正規表現の範囲記法( - )を実文字に展開したもの。
_JS_SPACE_CHARS = (
    "\t\n\x0b\x0c\r \u00a0\u1680"
    + "".join(chr(c) for c in range(0x2000, 0x200B))
    + "\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_NUMERIC_STRING = re.compile("[" + _JS_SPACE + "]*[0-9]+(\\.[0-9]+)?[" + _JS_SPACE + "]*")

def _token_count(v: float) -> float:
    """提供元が返したトークン数を、使える数値に整える。

    ⚠ TS SDK(packages/sdk/src/pricing.ts の tokenCount)と backend(livePricing.ts)と
    **同じ規則で保つ**。非数値・NaN・Infinity・0 以下はすべて 0 にする。整えないと、NaN は
    段階の比較が常に偽になって静かに安い段階が選ばれ、金額そのものも NaN になって
    取り込みで record ごと弾かれる。

    数字だけの文字列は受ける(互換ホストが文字列で返すことがあり、捨てると
    キャッシュ割引が消えて金額が実際より高く出る)。⚠ **言語の既定の変換に任せない**。
    float は "1_000" を 1000 にし、JavaScript の Number は "0x10" を 16 にする。
    どちらも相手側では別の答えになるので、両方で同じに書ける形に絞る。
    bool は int の一種なので明示的に外す(True が 1 トークンとして通ってしまう)。
    """
    if isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        f = float(v)
    # ⚠ 数字も空白も、JavaScript と同じ集合を明示的に書く。既定のクラスに任せると
    #    Python の \d は全角数字(１２３)を、\s は U+001C〜001F を拾うが JavaScript は
    #    拾わない。前者は金額が割れ(2026-07-27 実測)、後者は正規表現を通ったあとで
    #    float() が ValueError を投げて呼び出しごと落ちた(round 10 で実測)。
    elif isinstance(v, str) and _NUMERIC_STRING.fullmatch(v):
        # ⚠ 前後の空白は自分で剥がしてから渡す。float() が受ける空白は Python の \s より
        #    狭く、BOM(U+FEFF)などは正規表現を通ったあとで ValueError になる。JavaScript の
        #    Number は同じ入力を数値として読むので、剥がさないと金額が割れる(round 10 実測)。
        f = float(v.strip(_JS_SPACE_CHARS))
    else:
        return 0.0
    if f != f or f == float("inf") or f == float("-inf") or f <= 0:
        return 0.0
    return f


def _round_usd(value: float) -> float:
    """金額を小数 6 桁に丸める。⚠ 組み込みの ``round`` は使わない。

    Python の ``round`` は銀行家丸め(ちょうど半分は偶数側へ)で、JavaScript の
    ``Math.round``(半分は切り上げ)と結果が食い違う。同じ呼び出しなのに、TypeScript
    版で送ったか Python 版で送ったかで金額が 1/1,000,000 ドルずれる状態だった
    (2026-07-27 に 4 箇所で実測)。観測ツールが出す数字が言語で変わってはいけない。
    """
    scaled = value * 1_000_000
    # 半分は絶対値の大きい側へ = JavaScript の Math.round と同じ向き(負値は扱わないが
    # 符号に依存しない形にしておく)。
    rounded = math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    return rounded / 1_000_000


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


def _select_tier(entry: PricingEntry, prompt_tokens: int) -> PricingEntry:
    """プロンプトの量から段階を選ぶ。段階が無ければそのまま返す。

    ⚠ 比較は「以上」。公式の表記が reaches(到達)なので、ちょうど閾値の要求は
    高い方になる。「超えたら」にすると境界ちょうどの要求だけ半額になる。
    """
    tier = entry.get("long_context")
    if tier is None or prompt_tokens < tier["threshold_prompt_tokens"]:
        return entry
    out: PricingEntry = {
        "input_per_1m": tier["input_per_1m"],
        "output_per_1m": tier["output_per_1m"],
    }
    if "cached_input_per_1m" in tier:
        out["cached_input_per_1m"] = tier["cached_input_per_1m"]
    return out


def _match_pricing_entry(
    provider_pricing: dict[str, PricingEntry], normalized: str
) -> PricingEntry | None:
    """Exact match first, then longest-prefix match (e.g. "gpt-4o-2024-..." -> "gpt-4o")."""
    if normalized in provider_pricing:
        return provider_pricing[normalized]
    # ⚠ 「-latest」は各社が使う別名で、同じ系列の最新版を指す。剥がして同じ系列の値で
    #    計算する。剥がさないと、別名で呼んだ利用者だけコスト 0 の行になる
    #    (2026-07-26 publish ゲートで検出。TS SDK / backend と同じ規則)。
    if normalized.endswith("-latest"):
        base = normalized[: -len("-latest")]
        if base in provider_pricing:
            return provider_pricing[base]
    # prefix match は version/date 派生だけに限定する(backend livePricing /
    # TS SDK と同一規則: key の直後が "-" + 数字)。加えて SDK 側は旧世代の
    # 裸 key(claude-opus-4 等)を持つため、存在しない claude-opus-4-80 /-800 が
    # 旧世代の高単価($15/$75)に吸われる衝突が起きる。より長い既知 key と同じ
    # 前置きを共有する model は「その長い key の未知派生」とみなし fail-closed に
    # 倒す(2026-07-24 Opus 5 publish ゲートで 2 度検出)。
    keys = sorted(provider_pricing.keys(), key=len, reverse=True)
    for key in keys:
        if not normalized.startswith(f"{key}-"):
            continue
        nxt = normalized[len(key) + 1 : len(key) + 2]
        if not ("0" <= nxt <= "9"):
            continue
        shadowed = any(
            other != key
            and len(other) > len(key)
            and other.startswith(f"{key}-")
            and normalized.startswith(other)
            for other in keys
        )
        if shadowed:
            continue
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
    # ⚠ **自前で計算し直さない。** キャッシュ有無で 2 本に分けていたせいで、丸めと
    #    トークン数の整えを片方にだけ入れる取りこぼしが実際に起きた(2026-07-27 に
    #    負のトークン数で -0.000001 を返し、TS 側は 0 だった)。キャッシュ 0 件は
    #    キャッシュ版の特別な場合でしかないので、そちらに委ねて 1 本にする。
    return calculate_cost_with_cache(provider, model, prompt_tokens, completion_tokens, 0, 0)[0]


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
    base = _match_pricing_entry(provider_pricing, normalized)
    if base is None:
        _warn_once_unknown(f"{provider}:{model}", f'unknown {provider} model "{model}"')
        return (0.0, 0.0)
    # ⚠ 段階を先に選ぶ。低い方のままだと 25 万トークンの要求がちょうど半額になり、
    #    呼び出し前の予算ゲートが止めるべき支出を通す(2026-07-26 実測)。
    entry = _select_tier(base, _token_count(prompt_tokens))

    mult = CACHE_MULTIPLIERS.get(provider, {"read": 1.0, "write": 1.0})
    # キャッシュ分はプロンプトの一部なので、プロンプト数で頭打ちにする。提供元が
    # プロンプトより大きいキャッシュ数を返すことがあり、頭打ちが無いと、すでに数えた
    # ぶんの上に追加で課金されて金額が静かに大きく出る。⚠ uncached 側の 0 止めだけ
    # では防げない(read / write は膨らんだ値のまま単価に掛かる)。
    prompt = _token_count(prompt_tokens)
    read = min(_token_count(cached_read_tokens), prompt)
    write = min(_token_count(cached_write_tokens), prompt - read)
    uncached = prompt - read - write
    in_rate = entry["input_per_1m"] / 1_000_000
    # Per-model cached price wins over the provider-wide ratio (OpenAI 5.x = 10%
    # of input vs the 4o-era 50%; carried per entry, verified 2026-07-12).
    cached_per_1m = entry.get("cached_input_per_1m")
    read_rate = cached_per_1m / 1_000_000 if cached_per_1m is not None else in_rate * mult["read"]
    input_cost = uncached * in_rate + read * read_rate + write * in_rate * mult["write"]
    output_cost = (_token_count(completion_tokens) / 1_000_000) * entry["output_per_1m"]
    cache_savings = read * (in_rate - read_rate)
    return (_round_usd(input_cost + output_cost), _round_usd(cache_savings))
