"""Propagation of the prompt version ID into calls (mirror of the TS promptContext.test.ts).

Pins that wrapped calls inside with_prompt automatically get tags["prompt"]
({name}@v{version}), plus resolve_prompt's TTL cache / stale fallback.
HTTP is faked by monkeypatching urllib.request.urlopen (no real network).
"""

from __future__ import annotations

import io
import json
import time
import urllib.error
from typing import Any

import pytest

from argosvix import (
    ArgosvixConfig,
    ArgosvixPromptError,
    get_recorder,
    resolve_prompt,
    with_prompt,
    wrap,
)
from argosvix.prompts import _clear_prompt_cache

_CFG = dict(api_key="argosvix_live_test", flush_interval_ms=60_000)


class _Usage:
    def __init__(self) -> None:
        self.prompt_tokens = 10
        self.completion_tokens = 5
        self.total_tokens = 15


class _Resp:
    def __init__(self) -> None:
        self.model = "gpt-5.5"
        self.usage = _Usage()


class _Completions:
    def create(self, **kwargs: Any) -> _Resp:
        return _Resp()


class OpenAI:
    def __init__(self) -> None:
        self.chat = type("C", (), {"completions": _Completions()})()


## ----------------------------------------------------------------------
## with_prompt: automatic tags["prompt"] attachment
## ----------------------------------------------------------------------


def test_with_prompt_dict_tags_call() -> None:
    """Calls inside with_prompt({name, version}) get the prompt tag."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_prompt({"name": "support-bot", "version": 3}):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
        )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags == {"prompt": "support-bot@v3"}


def test_with_prompt_string_form() -> None:
    """The string form (a direct tag) is also accepted."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    with with_prompt("faq@v12"):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
        )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags == {"prompt": "faq@v12"}


def test_explicit_prompt_tag_wins() -> None:
    """An explicit tags["prompt"] takes precedence over the ambient one."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(tags={"prompt": "manual@v1"}, **_CFG))
    with with_prompt({"name": "support-bot", "version": 3}):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
        )
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags == {"prompt": "manual@v1"}


def test_no_prompt_tag_outside_with_prompt() -> None:
    """No prompt tag is attached outside with_prompt."""
    client = OpenAI()
    wrap(client, ArgosvixConfig(**_CFG))
    client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
    )
    rec = get_recorder(client)
    assert rec is not None
    assert "prompt" not in (rec._buffer[0].tags or {})


## ----------------------------------------------------------------------
## resolve_prompt
## ----------------------------------------------------------------------

_PROMPT_BODY = {
    "prompt": {
        "id": "pr_1",
        "name": "support-bot",
        "version": 3,
        "template": "You are a support agent.",
        "variables": ["tone"],
    },
    "label": "production",
}


class _FakeResponse:
    """Minimal fake of the urlopen return value (context manager + read)."""

    def __init__(self, body: dict[str, Any]) -> None:
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    # The module-level TTL cache is shared across tests, so reset every time.
    _clear_prompt_cache()


def test_resolve_prompt_returns_tagged_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Calls the resolve API and returns the tagged version."""
    calls: list[str] = []

    def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeResponse:
        calls.append(req.full_url)
        return _FakeResponse(_PROMPT_BODY)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    p = resolve_prompt("support-bot", api_key="argk_x")
    assert p.version == 3
    assert "support agent" in p.template
    assert p.tag == "support-bot@v3"
    assert p.variables == ["tone"]
    assert "/v1/prompts/resolve?name=support-bot&label=production" in calls[0]


def test_resolve_prompt_ttl_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """A repeat call within the TTL does not fetch (cached)."""
    calls: list[str] = []

    def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeResponse:
        calls.append(req.full_url)
        return _FakeResponse(_PROMPT_BODY)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    resolve_prompt("support-bot", api_key="argk_x")
    resolve_prompt("support-bot", api_key="argk_x")
    assert len(calls) == 1


def test_resolve_prompt_stale_fallback_on_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On a network outage, the stale cache is returned when present."""
    state = {"count": 0}

    def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeResponse:
        state["count"] += 1
        if state["count"] > 1:
            raise OSError("network down")
        return _FakeResponse(_PROMPT_BODY)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    # TTL of 1ms expires immediately -> the second fetch fails -> stale fallback.
    first = resolve_prompt("support-bot", api_key="argk_x", cache_ttl_ms=1)
    time.sleep(0.005)
    second = resolve_prompt("support-bot", api_key="argk_x", cache_ttl_ms=1)
    assert state["count"] == 2
    assert second.tag == first.tag


def test_resolve_prompt_404_without_cache_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 404 with no cache raises (a nonexistent deployment is never silently swallowed)."""

    def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeResponse:
        raise urllib.error.HTTPError(
            req.full_url, 404, "Not Found", None, io.BytesIO(b'{"error":"not found"}')
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(ArgosvixPromptError, match="404"):
        resolve_prompt("missing", api_key="argk_x")
