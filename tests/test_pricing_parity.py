"""TypeScript SDK と同じ答えを返すことを、共通の答え合わせファイルで確かめる。

2026-07-27 導入。publish 前レビュー 6 ラウンド目で、同じ呼び出しなのに TypeScript 版と
Python 版で金額が食い違う点が 4 つ見つかった(組み込み ``round`` の銀行家丸め)。
どちらの SDK で送ったかで数字が変わる状態は、観測ツールとして成立しない。

答え合わせファイルは TypeScript 側が生成する(``npm run lint:pricingparity:write``)。
⚠ **こちらで作らない。** 両方が自分で作った答えを見せ合っても、ずれは見つからない。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from argosvix.pricing import calculate_cost_with_cache

GOLDEN = (
    Path(__file__).resolve().parents[2] / "sdk" / "src" / "__tests__" / "pricing-golden.json"
)


def _rows() -> list[dict]:
    if not GOLDEN.exists():  # pragma: no cover - 生成漏れは下のテストが落として知らせる
        return []
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    # ⚠ 番人の情報(coverage)は金額の行と別の場所に置いてある。混ぜて置いて「番人の行を
    #    見分けて外す」形にすると、鍵がぶつかった行を取りこぼす(2026-07-27 round 10)。
    return data["rows"]


def test_golden_file_exists() -> None:
    assert GOLDEN.exists(), (
        f"答え合わせファイルが無い: {GOLDEN}\n"
        "リポジトリのルートで npm run lint:pricingparity:write を実行して commit する"
    )


@pytest.mark.parametrize("row", _rows(), ids=lambda r: f"{r['provider']}:{r['model']}@{r['promptTokens']}")
def test_matches_typescript(row: dict) -> None:
    cost, savings = calculate_cost_with_cache(
        row["provider"],
        row["model"],
        row["promptTokens"],
        row["completionTokens"],
        row["cachedReadTokens"],
        row["cachedWriteTokens"],
    )
    assert cost == row["costUsd"], (
        f"{row['provider']}:{row['model']} @{row['promptTokens']} トークンで金額が食い違う"
    )
    assert savings == row["cacheSavingsUsd"], (
        f"{row['provider']}:{row['model']} @{row['promptTokens']} トークンで節約額が食い違う"
    )
