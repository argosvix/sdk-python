"""Tests for rich token counts (reasoning / audio) plus TTFT capture (parity with the TS SDK)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap

_CFG = dict(api_key="argosvix_live_test", flush_interval_ms=60_000)


# --- Non-streaming: reasoning / audio from usage details ---------------------


class _Resp:
    def __init__(self, usage: Any) -> None:
        self.model = "o3"
        self.usage = usage


class _Completions:
    def create(self, **kwargs: Any) -> Any:
        usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=40, audio_tokens=3),
            prompt_tokens_details=SimpleNamespace(cached_tokens=0, audio_tokens=7),
        )
        return _Resp(usage)


class OpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_Completions())


def test_non_streaming_reasoning_and_audio() -> None:
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    client.chat.completions.create(model="o3", messages=[{"role": "user", "content": "hi"}])
    rec = get_recorder(client)
    assert rec is not None
    r = rec._buffer[0]
    assert r.reasoning_tokens == 40
    assert r.audio_tokens == 10  # input 7 + output 3
    assert r.ttft_ms is None
    d = r.to_dict()
    assert d["reasoningTokens"] == 40
    assert d["audioTokens"] == 10
    assert "ttftMs" not in d


class _PlainCompletions:
    def create(self, **kwargs: Any) -> Any:
        return _Resp(SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15))


class PlainOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_PlainCompletions())


def test_non_streaming_without_details_is_unset() -> None:
    client = PlainOpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    client.chat.completions.create(model="gpt-5.5", messages=[])
    rec = get_recorder(client)
    assert rec is not None
    r = rec._buffer[0]
    assert r.reasoning_tokens is None
    assert r.audio_tokens is None
    assert "reasoningTokens" not in r.to_dict()


# --- Streaming: TTFT plus reasoning / audio from the final usage -------------


class _StreamChunk:
    def __init__(self, model: str, *, delta: Any = None, usage: Any = None) -> None:
        self.model = model
        self.usage = usage
        if delta is not None:
            self.choices = [SimpleNamespace(delta=delta, finish_reason=None)]
        else:
            self.choices = []


class _StreamCompletions:
    def create(self, **kwargs: Any) -> Any:
        final_usage = SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=50,
            total_tokens=150,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=12, audio_tokens=0),
            prompt_tokens_details=SimpleNamespace(cached_tokens=0, audio_tokens=4),
        )
        return iter(
            [
                _StreamChunk("gpt-5.5", delta=SimpleNamespace(content="he")),
                _StreamChunk("gpt-5.5", delta=SimpleNamespace(content="llo")),
                _StreamChunk("gpt-5.5", usage=final_usage),
            ]
        )


class StreamOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_StreamCompletions())


def test_streaming_ttft_and_rich_tokens() -> None:
    client = StreamOpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(
        model="gpt-5.5", messages=[], stream=True
    )
    for _chunk in stream:
        pass
    rec = get_recorder(client)
    assert rec is not None
    r = rec._buffer[0]
    assert isinstance(r.ttft_ms, int)
    assert r.ttft_ms >= 0
    assert r.reasoning_tokens == 12
    assert r.audio_tokens == 4
    assert r.completion_tokens == 50
    assert r.to_dict()["ttftMs"] == r.ttft_ms


class _RoleOnlyCompletions:
    def create(self, **kwargs: Any) -> Any:
        return iter(
            [
                _StreamChunk("gpt-5.5", delta=SimpleNamespace(role="assistant")),
                _StreamChunk(
                    "gpt-5.5",
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                ),
            ]
        )


class RoleOnlyOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_RoleOnlyCompletions())


def test_streaming_role_only_delta_does_not_trigger_ttft() -> None:
    client = RoleOnlyOpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    stream = client.chat.completions.create(model="gpt-5.5", messages=[], stream=True)
    for _chunk in stream:
        pass
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].ttft_ms is None  # role only = first token never arrived


# --- Moonshot Kimi 形の usage(top-level cached_tokens)-----------------------
# platform.kimi.ai/docs/api/chat の usage 形は { prompt_tokens, completion_tokens,
# total_tokens, cached_tokens } で prompt_tokens_details を持たない。
# Codex 2026-07-17 publish blocker: この形を読まないと cache hit 分が全額課金になる。


class _KimiResp:
    def __init__(self) -> None:
        self.model = "kimi-k3"
        self.usage = SimpleNamespace(
            prompt_tokens=1_000_000,
            completion_tokens=1_000_000,
            total_tokens=2_000_000,
            cached_tokens=500_000,
        )


class _KimiCompletions:
    def create(self, **kwargs: Any) -> Any:
        return _KimiResp()


class KimiOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_KimiCompletions())


def test_moonshot_kimi_top_level_cached_tokens() -> None:
    client = KimiOpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    client.chat.completions.create(model="kimi-k3", messages=[{"role": "user", "content": "hi"}])
    rec = get_recorder(client)
    assert rec is not None
    r = rec._buffer[0]
    assert r.cached_read_tokens == 500_000
    # 非キャッシュ 500k × $3/1M + キャッシュ 500k × $0.3/1M + 出力 1M × $15/1M
    assert abs(r.cost_usd - 16.65) < 1e-6
    assert abs((r.cache_savings_usd or 0) - 1.35) < 1e-6


def test_base_url_detection_records_real_provider() -> None:
    """base_url が Moonshot / xAI なら実プロバイダーで記録(2026-07-17 判別)。"""

    def make(base_url: str, model: str) -> Any:
        class Resp:
            def __init__(self) -> None:
                self.model = model
                self.usage = SimpleNamespace(
                    prompt_tokens=1_000_000, completion_tokens=1_000_000, total_tokens=2_000_000
                )

        class Completions:
            def create(self, **kw: Any) -> Any:
                return Resp()

        class Client:
            def __init__(self) -> None:
                self.base_url = base_url
                self.chat = SimpleNamespace(completions=Completions())

        return Client()

    kimi = make("https://api.moonshot.ai/v1", "kimi-k3")
    wrap(kimi, ArgosvixConfig(**_CFG))
    kimi.chat.completions.create(model="kimi-k3", messages=[])
    r = get_recorder(kimi)._buffer[0]
    assert r.provider == "moonshot"
    assert abs(r.cost_usd - 18.0) < 1e-6

    grok = make("https://api.x.ai/v1", "grok-4.5")
    wrap(grok, ArgosvixConfig(**_CFG))
    grok.chat.completions.create(model="grok-4.5", messages=[])
    r = get_recorder(grok)._buffer[0]
    assert r.provider == "xai"
    # ⚠ プロンプト 100 万 = 長文脈の段階(20 万以上)。公式は「到達したら全トークンが
    #    高い方」なので $4/M + $12/M(2026-07-26 に段階単価へ対応)。TS SDK と同じ値。
    assert abs(r.cost_usd - 16.0) < 1e-6

    # 未知ホストは従来どおり openai(fallback 単価で計算成立)
    other = make("https://my-proxy.example.com/v1", "kimi-k3")
    wrap(other, ArgosvixConfig(**_CFG))
    other.chat.completions.create(model="kimi-k3", messages=[])
    r = get_recorder(other)._buffer[0]
    assert r.provider == "openai"
    assert abs(r.cost_usd - 18.0) < 1e-6


def test_dashscope_detection_and_aliyuncs_negative() -> None:
    """DashScope ホストは alibaba、DashScope 以外の aliyuncs.com は openai のまま(2026-08-05)。

    cached_tokens は DashScope の OpenAI 互換応答の実形
    (usage.prompt_tokens_details.cached_tokens、qwencloud.com Context Cache docs)。
    """

    def make(base_url: str, model: str, cached: int = 0) -> Any:
        class Resp:
            def __init__(self) -> None:
                self.model = model
                self.usage = SimpleNamespace(
                    prompt_tokens=1_000_000,
                    completion_tokens=1_000_000,
                    total_tokens=2_000_000,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
                )

        class Completions:
            def create(self, **kw: Any) -> Any:
                return Resp()

        class Client:
            def __init__(self) -> None:
                self.base_url = base_url
                self.chat = SimpleNamespace(completions=Completions())

        return Client()

    qwen = make("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "qwen3.8-max")
    wrap(qwen, ArgosvixConfig(**_CFG))
    qwen.chat.completions.create(model="qwen3.8-max", messages=[])
    r = get_recorder(qwen)._buffer[0]
    assert r.provider == "alibaba"
    assert abs(r.cost_usd - 8.0) < 1e-6  # $2 + $6

    # implicit cache 50 万: 非キャッシュ 500k × $2/1M + キャッシュ 500k × $0.25/1M + 出力 $6
    cached_client = make("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3.8-max", cached=500_000)
    wrap(cached_client, ArgosvixConfig(**_CFG))
    cached_client.chat.completions.create(model="qwen3.8-max", messages=[])
    r = get_recorder(cached_client)._buffer[0]
    assert r.provider == "alibaba"
    assert abs(r.cost_usd - (1.0 + 0.125 + 6.0)) < 1e-6

    # positive: 公式 Base URL 一覧の region / workspace / trial 形も alibaba
    for h in (
        "https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1",
        "https://ws-1234.ap-southeast-1.maas.aliyuncs.com/v1",
        "https://trial.cn-beijing.maas.aliyuncs.com/v1",
    ):
        c = make(h, "qwen3.8-max")
        wrap(c, ArgosvixConfig(**_CFG))
        c.chat.completions.create(model="qwen3.8-max", messages=[])
        assert get_recorder(c)._buffer[0].provider == "alibaba", h

    # negative: DashScope でない aliyuncs.com は alibaba にしない(過度包摂の防止)
    oss = make("https://oss-cn-hangzhou.aliyuncs.com/v1", "qwen3.8-max")
    wrap(oss, ArgosvixConfig(**_CFG))
    oss.chat.completions.create(model="qwen3.8-max", messages=[])
    r = get_recorder(oss)._buffer[0]
    assert r.provider == "openai"
    assert abs(r.cost_usd - 8.0) < 1e-6


def test_meta_detection_and_meta_ai_negative() -> None:
    """api.meta.ai は meta、それ以外の meta.ai / meta.com は openai のまま(2026-09-03)。

    単価は dev.meta.ai/docs/pricing-rate-limits(標準 $1.25 / $4.25、キャッシュ $0.15、
    contributor $0.10 / $0.20、キャッシュ $0.002)。TS 側 wrapRichTokens.test.ts と同型。
    """

    def make(base_url: str, model: str, cached: int = 0) -> Any:
        class Resp:
            def __init__(self) -> None:
                self.model = model
                self.usage = SimpleNamespace(
                    prompt_tokens=1_000_000,
                    completion_tokens=1_000_000,
                    total_tokens=2_000_000,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
                )

        class Completions:
            def create(self, **kw: Any) -> Any:
                return Resp()

        class Client:
            def __init__(self) -> None:
                self.base_url = base_url
                self.chat = SimpleNamespace(completions=Completions())

        return Client()

    std = make("https://api.meta.ai/v1", "muse-spark-1.3")
    wrap(std, ArgosvixConfig(**_CFG))
    std.chat.completions.create(model="muse-spark-1.3", messages=[])
    r = get_recorder(std)._buffer[0]
    assert r.provider == "meta"
    assert abs(r.cost_usd - 5.5) < 1e-6  # $1.25 + $4.25

    # キャッシュ読み 50 万: 非キャッシュ 500k × $1.25/1M + キャッシュ 500k × $0.15/1M + 出力 $4.25
    cached_std = make("https://api.meta.ai/v1", "muse-spark-1.3", cached=500_000)
    wrap(cached_std, ArgosvixConfig(**_CFG))
    cached_std.chat.completions.create(model="muse-spark-1.3", messages=[])
    r = get_recorder(cached_std)._buffer[0]
    assert abs(r.cost_usd - (0.625 + 0.075 + 4.25)) < 1e-6

    # contributor 版は別 ID・別単価。"-contributor" は前方一致(キー + "-" + 数字)に当たらず明示キーで解決
    contrib = make("https://api.meta.ai/v1", "muse-spark-1.3-contributor", cached=500_000)
    wrap(contrib, ArgosvixConfig(**_CFG))
    contrib.chat.completions.create(model="muse-spark-1.3-contributor", messages=[])
    r = get_recorder(contrib)._buffer[0]
    assert r.provider == "meta"
    assert abs(r.cost_usd - (0.05 + 0.001 + 0.2)) < 1e-6

    # 日付つき派生名は前方一致で 1.3 の単価に落ちる
    dated = make("https://api.meta.ai/v1", "muse-spark-1.3-2026-08-15")
    wrap(dated, ArgosvixConfig(**_CFG))
    dated.chat.completions.create(model="muse-spark-1.3-2026-08-15", messages=[])
    assert abs(get_recorder(dated)._buffer[0].cost_usd - 5.5) < 1e-6

    # negative: meta.ai は消費者向け Meta AI と同じドメイン。公式 Base URL に載らないホストは meta にしない
    for h in ("https://www.meta.ai/v1", "https://graph.facebook.com/v1", "https://api.meta.com/v1"):
        c = make(h, "muse-spark-1.3")
        wrap(c, ArgosvixConfig(**_CFG))
        c.chat.completions.create(model="muse-spark-1.3", messages=[])
        r = get_recorder(c)._buffer[0]
        assert r.provider == "openai", h
        assert abs(r.cost_usd - 5.5) < 1e-6, h  # openai fallback ブロックにも muse-spark がある


def test_explicit_provider_override_still_wraps() -> None:
    """config.provider="moonshot" の明示指定でも wrap が成立する(Codex blocker 1 防御)。"""

    class Resp:
        def __init__(self) -> None:
            self.model = "kimi-k3"
            self.usage = SimpleNamespace(
                prompt_tokens=1_000_000, completion_tokens=1_000_000, total_tokens=2_000_000
            )

    class Completions:
        def create(self, **kw: Any) -> Any:
            return Resp()

    class Client:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=Completions())

    c = Client()
    wrap(c, ArgosvixConfig(provider="moonshot", **_CFG))
    c.chat.completions.create(model="kimi-k3", messages=[])
    rec = get_recorder(c)
    assert rec is not None, "wrap が成立していない(明示指定で recorder 未設定)"
    r = rec._buffer[0]
    assert r.provider == "moonshot"
    assert abs(r.cost_usd - 18.0) < 1e-6
