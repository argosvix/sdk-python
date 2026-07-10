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
