"""SDK-side resolution of deployed prompts (port of the TS prompts.ts).

Calls the backend GET /v1/prompts/resolve?name=&label= (available on Free) and
returns the current version for (name, label). Combined with ``with_prompt()``,
LLM calls generated with that prompt automatically get a ``prompt`` tag
({name}@v{version}), enabling per-version quality/cost comparison.

Example:
    from argosvix import resolve_prompt, with_prompt

    p = resolve_prompt("support-bot", api_key=os.environ["ARGOSVIX_API_KEY"])
    with with_prompt(p):
        client.chat.completions.create(...)  # call using p.template

Design (identical to the TS version):
    - TTL cache (default 60 seconds) avoids a resolve fetch on every call
      (production hot path).
    - On fetch failure (network outage / 5xx), a stale fallback returns the cached
      entry even when expired, so a transient prompt-fetch outage does not stop the
      application's main flow. With no cache, the error is raised. 4xx raises even
      when a cache entry exists (a nonexistent deployment (404) is never silently
      swallowed).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

DEFAULT_ENDPOINT = "https://ingest.argosvix.com"
DEFAULT_LABEL = "production"
DEFAULT_TTL_MS = 60_000
REQUEST_TIMEOUT_SECONDS = 10.0


class ArgosvixPromptError(Exception):
    """Permanent prompt-resolution error (4xx / malformed response / 5xx with no cache)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(f"[argosvix] resolve_prompt: {message}")
        self.status = status


@dataclass(frozen=True)
class ResolvedPrompt:
    """Return value of resolve_prompt(): the current version of a deployed prompt."""

    id: str
    """Version ID in the prompt registry."""
    name: str
    version: int
    template: str
    """The prompt body (template)."""
    variables: list[str] | None
    """List of {{var}} variable names (when specified at registration)."""
    label: str
    tag: str
    """Tag value for with_prompt / tags["prompt"] ({name}@v{version})."""


# Key = f"{endpoint}|{name}|{label}", value = (ResolvedPrompt, expiry epoch seconds).
# Entries are kept after expiry (they feed the stale fallback).
_cache: dict[str, tuple[ResolvedPrompt, float]] = {}


def _clear_prompt_cache() -> None:
    """Test-only: clear the cache."""
    _cache.clear()


def resolve_prompt(
    name: str,
    *,
    api_key: str,
    label: str = DEFAULT_LABEL,
    endpoint: str = DEFAULT_ENDPOINT,
    cache_ttl_ms: int = DEFAULT_TTL_MS,
) -> ResolvedPrompt:
    """Resolve the current version of the deployed prompt for (name, label).

    Args:
        name: Prompt name.
        api_key: Argosvix API key (argk_...).
        label: Deployment environment label. Default "production".
        endpoint: Backend endpoint. Default https://ingest.argosvix.com.
        cache_ttl_ms: Cache TTL in ms. 0 disables caching. Default 60000.

    Returns:
        ResolvedPrompt (tag = "{name}@v{version}").

    Raises:
        ArgosvixPromptError: 4xx / malformed response, or 5xx with no cache.
        Exception: Network outage with no cache (the original exception is re-raised).
    """
    # Include api_key in the cache key: in setups where one process uses keys for
    # multiple accounts, this prevents cross-account contamination where a prompt
    # cached for another account would be picked up (in-memory only).
    key = f"{api_key}|{endpoint}|{name}|{label}"
    hit = _cache.get(key)
    if hit is not None and hit[1] > time.time():
        return hit[0]

    query = urllib.parse.urlencode({"name": name, "label": label})
    url = f"{endpoint}/v1/prompts/resolve?{query}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        if hit is not None and e.code >= 500:
            return hit[0]  # stale allowed only for server failures (4xx is never swallowed)
        try:
            payload = json.loads(e.read().decode("utf-8"))
            message = payload.get("error") if isinstance(payload, dict) else None
        except Exception:  # noqa: BLE001 - reading the error body is best-effort
            message = None
        raise ArgosvixPromptError(
            f"resolve({name}, {label}) failed ({e.code}): {message or ''}", e.code
        ) from e
    except Exception:
        if hit is not None:
            return hit[0]  # network outage: stale fallback
        raise

    try:
        body: Any = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        body = None
    p = body.get("prompt") if isinstance(body, dict) else None
    if (
        not isinstance(p, dict)
        or not isinstance(p.get("id"), str)
        or not isinstance(p.get("name"), str)
        or not isinstance(p.get("version"), int)
        or not isinstance(p.get("template"), str)
    ):
        raise ArgosvixPromptError("unexpected response shape")
    variables = p.get("variables")
    value = ResolvedPrompt(
        id=p["id"],
        name=p["name"],
        version=p["version"],
        template=p["template"],
        variables=[str(v) for v in variables] if isinstance(variables, list) else None,
        label=label,
        tag=f"{p['name']}@v{p['version']}",
    )
    if cache_ttl_ms > 0:
        _cache[key] = (value, time.time() + cache_ttl_ms / 1000.0)
    return value
