# ⚠ このファイルは自動生成です。手で編集しないでください。
#
# 生成元 = packages/sdk/src/pricing.ts(唯一の正)
# 生成器 = scripts/gen-python-pricing.mjs
# 作り直す = npm run gen:pricing
#
# 単価表を 3 つ手で保っていた結果、publish 前レビューの 11 ラウンドで段階単価・
# キー集合・一致規則が繰り返し割れた。答え合わせファイルで縛ってはいたが、あれは
# 「同じ額を返すか」しか見ず、余計なモデルを持っていても気づけなかった。表そのものを
# 生成に切り替えて、その穴ごと無くした(2026-07-27)。
#
# ruff: noqa: E501
from __future__ import annotations

from typing import Any

GENERATED_PRICING: dict[str, dict[str, Any]] = {
    "openai": {
        "gpt-5.6": {
            "input_per_1m": 4.0,
            "output_per_1m": 20.0,
            "cached_input_per_1m": 0.4,
            "long_context": {
                "threshold_prompt_tokens": 272001,
                "input_per_1m": 8.0,
                "output_per_1m": 30.0,
                "cached_input_per_1m": 0.8,
            },
        },
        "gpt-5.6-sol": {
            "input_per_1m": 4.0,
            "output_per_1m": 20.0,
            "cached_input_per_1m": 0.4,
            "long_context": {
                "threshold_prompt_tokens": 272001,
                "input_per_1m": 8.0,
                "output_per_1m": 30.0,
                "cached_input_per_1m": 0.8,
            },
        },
        "gpt-5.6-terra": {
            "input_per_1m": 2.0,
            "output_per_1m": 12.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 272001,
                "input_per_1m": 4.0,
                "output_per_1m": 18.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "gpt-5.6-luna": {
            "input_per_1m": 0.2,
            "output_per_1m": 1.2,
            "cached_input_per_1m": 0.02,
            "long_context": {
                "threshold_prompt_tokens": 272001,
                "input_per_1m": 0.4,
                "output_per_1m": 1.8,
                "cached_input_per_1m": 0.04,
            },
        },
        "gpt-5.5": {
            "input_per_1m": 5.0,
            "output_per_1m": 30.0,
            "cached_input_per_1m": 0.5,
            "long_context": {
                "threshold_prompt_tokens": 272001,
                "input_per_1m": 10.0,
                "output_per_1m": 45.0,
                "cached_input_per_1m": 1.0,
            },
        },
        "grok-4.7": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.5,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 1.0,
            },
        },
        "grok-4.6": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.5,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 1.0,
            },
        },
        "grok-4.5": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.3,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 0.6,
            },
        },
        "grok-4.3": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-build-0.1": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-build-latest": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.3,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 0.6,
            },
        },
        "grok-code-fast-1": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-code-fast": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-code-fast-1-0825": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning-gv2": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-non-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning-gv2": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-experimental-beta-0304": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-experimental-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-beta-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "kimi-k3": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
            "cached_input_per_1m": 0.3,
        },
        "kimi-k2.7-code": {
            "input_per_1m": 0.95,
            "output_per_1m": 4.0,
            "cached_input_per_1m": 0.19,
        },
        "qwen3.8-max": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.25,
        },
        "qwen3.8-flash": {
            "input_per_1m": 0.16,
            "output_per_1m": 0.47,
            "cached_input_per_1m": 0.016,
        },
        "muse-spark-1.3": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.2": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.1": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.3-contributor": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.2,
            "cached_input_per_1m": 0.002,
        },
        "muse-spark-1.2-contributor": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.2,
            "cached_input_per_1m": 0.002,
        },
        "glm-5.3-flash": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.5,
            "cached_input_per_1m": 0.03,
        },
        "deepseek-v4-flash": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
        "deepseek-v4-pro": {
            "input_per_1m": 0.435,
            "output_per_1m": 0.87,
            "cached_input_per_1m": 0.003625,
        },
        "deepseek-chat": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
        "deepseek-reasoner": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
        "gpt-5.4": {
            "input_per_1m": 2.5,
            "output_per_1m": 15.0,
            "cached_input_per_1m": 0.25,
        },
        "gpt-5.4-mini": {
            "input_per_1m": 0.75,
            "output_per_1m": 4.5,
            "cached_input_per_1m": 0.075,
        },
        "gpt-5.4-nano": {
            "input_per_1m": 0.2,
            "output_per_1m": 1.25,
            "cached_input_per_1m": 0.02,
        },
        "gpt-5.3-codex": {
            "input_per_1m": 1.75,
            "output_per_1m": 14.0,
            "cached_input_per_1m": 0.175,
        },
        "gpt-5-mini": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.6,
        },
        "gpt-5-nano": {
            "input_per_1m": 0.05,
            "output_per_1m": 0.2,
        },
        "gpt-4o": {
            "input_per_1m": 2.5,
            "output_per_1m": 10.0,
        },
        "gpt-4o-mini": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.6,
        },
        "o1": {
            "input_per_1m": 15.0,
            "output_per_1m": 60.0,
        },
        "o1-mini": {
            "input_per_1m": 3.0,
            "output_per_1m": 12.0,
        },
    },
    "xai": {
        "grok-4.7": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.5,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 1.0,
            },
        },
        "grok-4.6": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.5,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 1.0,
            },
        },
        "grok-4.5": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.3,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 0.6,
            },
        },
        "grok-4.3": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-build-0.1": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-build-latest": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.3,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 4.0,
                "output_per_1m": 12.0,
                "cached_input_per_1m": 0.6,
            },
        },
        "grok-code-fast-1": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-code-fast": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-code-fast-1-0825": {
            "input_per_1m": 1.0,
            "output_per_1m": 2.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.0,
                "output_per_1m": 4.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-reasoning-gv2": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-latest-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-0304-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-experimental-beta-non-reasoning-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-beta-0309-non-reasoning": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-non-reasoning-gv2": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-experimental-beta-0304": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-experimental-beta-latest": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "grok-4.20-multi-agent-beta-0309": {
            "input_per_1m": 1.25,
            "output_per_1m": 2.5,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200000,
                "input_per_1m": 2.5,
                "output_per_1m": 5.0,
                "cached_input_per_1m": 0.4,
            },
        },
    },
    "moonshot": {
        "kimi-k3": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
            "cached_input_per_1m": 0.3,
        },
        "kimi-k2.7-code": {
            "input_per_1m": 0.95,
            "output_per_1m": 4.0,
            "cached_input_per_1m": 0.19,
        },
    },
    "deepseek": {
        "deepseek-v4-flash": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
        "deepseek-v4-pro": {
            "input_per_1m": 0.435,
            "output_per_1m": 0.87,
            "cached_input_per_1m": 0.003625,
        },
        "deepseek-chat": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
        "deepseek-reasoner": {
            "input_per_1m": 0.14,
            "output_per_1m": 0.28,
            "cached_input_per_1m": 0.0028,
        },
    },
    "alibaba": {
        "qwen3.8-max": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
            "cached_input_per_1m": 0.25,
        },
        "qwen3.8-flash": {
            "input_per_1m": 0.16,
            "output_per_1m": 0.47,
            "cached_input_per_1m": 0.016,
        },
    },
    "meta": {
        "muse-spark-1.3": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.2": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.1": {
            "input_per_1m": 1.25,
            "output_per_1m": 4.25,
            "cached_input_per_1m": 0.15,
        },
        "muse-spark-1.3-contributor": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.2,
            "cached_input_per_1m": 0.002,
        },
        "muse-spark-1.2-contributor": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.2,
            "cached_input_per_1m": 0.002,
        },
    },
    "anthropic": {
        "claude-fable-5-1": {
            "input_per_1m": 10.0,
            "output_per_1m": 50.0,
            "cached_input_per_1m": 0.25,
        },
        "claude-mythos-5-1": {
            "input_per_1m": 10.0,
            "output_per_1m": 50.0,
            "cached_input_per_1m": 0.25,
        },
        "claude-fable-5": {
            "input_per_1m": 10.0,
            "output_per_1m": 50.0,
        },
        "claude-sonnet-5": {
            "input_per_1m": 2.0,
            "output_per_1m": 10.0,
        },
        "claude-mythos-5": {
            "input_per_1m": 10.0,
            "output_per_1m": 50.0,
        },
        "claude-opus-5": {
            "input_per_1m": 5.0,
            "output_per_1m": 25.0,
        },
        "claude-opus-4-8": {
            "input_per_1m": 5.0,
            "output_per_1m": 25.0,
        },
        "claude-opus-4-7": {
            "input_per_1m": 5.0,
            "output_per_1m": 25.0,
        },
        "claude-opus-4-6": {
            "input_per_1m": 5.0,
            "output_per_1m": 25.0,
        },
        "claude-opus-4-5": {
            "input_per_1m": 5.0,
            "output_per_1m": 25.0,
        },
        "claude-sonnet-4-6": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-sonnet-4-5": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-haiku-4-5": {
            "input_per_1m": 1.0,
            "output_per_1m": 5.0,
        },
        "claude-opus-4-1-20250805": {
            "input_per_1m": 15.0,
            "output_per_1m": 75.0,
        },
        "claude-opus-4-1": {
            "input_per_1m": 15.0,
            "output_per_1m": 75.0,
        },
        "claude-opus-4-20250514": {
            "input_per_1m": 15.0,
            "output_per_1m": 75.0,
        },
        "claude-opus-4": {
            "input_per_1m": 15.0,
            "output_per_1m": 75.0,
        },
        "claude-sonnet-4-20250514": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-sonnet-4": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-3-5-sonnet-latest": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-3-5-sonnet-20241022": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-3-5-sonnet": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-3-5-haiku-latest": {
            "input_per_1m": 0.8,
            "output_per_1m": 4.0,
        },
        "claude-3-5-haiku-20241022": {
            "input_per_1m": 0.8,
            "output_per_1m": 4.0,
        },
        "claude-3-5-haiku": {
            "input_per_1m": 0.8,
            "output_per_1m": 4.0,
        },
        "claude-3-opus": {
            "input_per_1m": 15.0,
            "output_per_1m": 75.0,
        },
        "claude-3-sonnet": {
            "input_per_1m": 3.0,
            "output_per_1m": 15.0,
        },
        "claude-3-haiku": {
            "input_per_1m": 0.25,
            "output_per_1m": 1.25,
        },
    },
    "gemini": {
        "gemini-3.8-flash": {
            "input_per_1m": 0.75,
            "output_per_1m": 3.75,
        },
        "gemini-3.6-flash": {
            "input_per_1m": 1.5,
            "output_per_1m": 7.5,
        },
        "gemini-3.5-flash-lite": {
            "input_per_1m": 0.3,
            "output_per_1m": 2.5,
        },
        "gemini-3.5-flash": {
            "input_per_1m": 1.5,
            "output_per_1m": 9.0,
        },
        "gemini-3.1-pro": {
            "input_per_1m": 2.0,
            "output_per_1m": 12.0,
            "cached_input_per_1m": 0.2,
            "long_context": {
                "threshold_prompt_tokens": 200001,
                "input_per_1m": 4.0,
                "output_per_1m": 18.0,
                "cached_input_per_1m": 0.4,
            },
        },
        "gemini-3-flash": {
            "input_per_1m": 0.5,
            "output_per_1m": 3.0,
        },
        "gemini-2.5-pro": {
            "input_per_1m": 1.25,
            "output_per_1m": 10.0,
            "cached_input_per_1m": 0.125,
            "long_context": {
                "threshold_prompt_tokens": 200001,
                "input_per_1m": 2.5,
                "output_per_1m": 15.0,
                "cached_input_per_1m": 0.25,
            },
        },
        "gemini-2.5-flash": {
            "input_per_1m": 0.3,
            "output_per_1m": 2.5,
        },
        "gemini-2.0-flash": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.4,
        },
        "gemini-2.0-pro": {
            "input_per_1m": 1.25,
            "output_per_1m": 5.0,
        },
        "gemini-1.5-pro": {
            "input_per_1m": 1.25,
            "output_per_1m": 5.0,
        },
        "gemini-1.5-flash": {
            "input_per_1m": 0.075,
            "output_per_1m": 0.3,
        },
    },
    "mistral": {
        "mistral-large-latest": {
            "input_per_1m": 0.5,
            "output_per_1m": 1.5,
        },
        "mistral-medium-latest": {
            "input_per_1m": 1.5,
            "output_per_1m": 7.5,
        },
        "mistral-small-latest": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.6,
        },
        "ministral-8b-latest": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.15,
        },
        "ministral-3b-latest": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.1,
        },
        "pixtral-large-latest": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
        },
        "codestral-latest": {
            "input_per_1m": 0.3,
            "output_per_1m": 0.9,
        },
        "open-mistral-nemo": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.15,
        },
        "open-mixtral-8x7b": {
            "input_per_1m": 0.7,
            "output_per_1m": 0.7,
        },
        "open-mixtral-8x22b": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
        },
        "mistral-large": {
            "input_per_1m": 0.5,
            "output_per_1m": 1.5,
        },
        "mistral-small": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.6,
        },
        "mistral-medium": {
            "input_per_1m": 1.5,
            "output_per_1m": 7.5,
        },
        "ministral-8b": {
            "input_per_1m": 0.15,
            "output_per_1m": 0.15,
        },
        "ministral-3b": {
            "input_per_1m": 0.1,
            "output_per_1m": 0.1,
        },
        "pixtral-large": {
            "input_per_1m": 2.0,
            "output_per_1m": 6.0,
        },
        "codestral": {
            "input_per_1m": 0.3,
            "output_per_1m": 0.9,
        },
    },
}
