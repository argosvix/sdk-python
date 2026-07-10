"""Runtime budget gate (client-side enforcement in the Python SDK).

Opting in via `ArgosvixConfig(budget_gate=True)` makes wrapped clients evaluate the
monthly budget settings plus current-month spend from the backend `/v1/gate/budget`
locally before each LLM call, raising ArgosvixBudgetExceededError to stop the call
when the limit is exceeded.

Design (same semantics as the TypeScript SDK's budgetGate.ts):
- Settings and spend are TTL-cached (ttlSeconds from the backend response, default 60s).
- Stale-while-revalidate: as long as a snapshot exists, evaluation is immediate even
  when stale. A synchronous fetch only happens when there has never been a snapshot,
  or when a fail_closed gate is stale.
- Single-flight: only one thread fetches at a time. Other threads evaluate immediately
  against the snapshot (or fail open if none exists), preventing a thundering herd.
- Failure backoff: after a failed fetch, no retry happens for FAILURE_RETRY_SECONDS,
  so a backend outage does not cause a 3-second blocking fetch on every call.
- The fetch never leaks exceptions (except Exception): even malformed-response
  exceptions from http.client are swallowed to honor the fail_open contract.
- Spend within a TTL window is corrected via local accumulation from the recorder.
  On a successful fetch, only the amount accumulated before the fetch started is
  subtracted, so spend recorded during the fetch is not lost.
- fail_open (default): calls pass when the backend is unreachable or settings have
  not been fetched.
- fail_closed: when the backend gate setting is fail_closed and the cache is stale
  beyond MAX_STALE_MULTIPLIER x TTL, ArgosvixBudgetGateUnavailableError is raised.
  Before the first successful fetch, config.budget_gate_fail_closed (default False)
  applies.
- Async wrappers use check_async(), which offloads the blocking fetch via
  asyncio.to_thread only when a refresh is needed.

Known limitation: methods the SDK does not wrap (streaming-only methods such as
generate_content_stream / chat.stream) are neither observed nor enforced.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

from argosvix.policy_scan import sanitize_model_for_message, scan_policy_violation
from argosvix.types import ArgosvixConfig

logger = logging.getLogger("argosvix")

DEFAULT_GATE_ENDPOINT = "https://ingest.argosvix.com/v1/gate/config"
INGEST_SUFFIX = "/v1/ingest"

FETCH_TIMEOUT_SECONDS = 3.0
DEFAULT_TTL_SECONDS = 60.0
# Minimum retry interval after a failed fetch (protects the hot path during outages).
FAILURE_RETRY_SECONDS = 30.0
# If the cache has not been refreshed for more than this multiple of the TTL,
# the gate state is treated as unknown.
MAX_STALE_MULTIPLIER = 5


def canonicalize_model_name(model: str) -> str:
    """Canonical form of a model name.

    Strips the provider prefix that Gemini SDKs keep ("models/gemini-pro") so that
    allowlist comparison behaves identically in the TS and Python SDKs.
    """
    return model[len("models/"):] if model.startswith("models/") else model


class ArgosvixBudgetExceededError(Exception):
    """Raised when an LLM call is blocked before execution because the monthly budget limit was exceeded."""

    def __init__(self, spent_usd: float, limit_usd: float) -> None:
        super().__init__(
            f"[argosvix] budget gate: monthly spend ${spent_usd:.4f} reached the "
            f"limit ${limit_usd:.2f}; call blocked before the provider request"
        )
        self.spent_usd = spent_usd
        self.limit_usd = limit_usd


class ArgosvixBudgetGateUnavailableError(Exception):
    """Raised when a call is blocked because the gate state is unavailable under a fail_closed configuration."""

    def __init__(self) -> None:
        super().__init__(
            "[argosvix] runtime gate: gate state is unavailable and enforce mode is "
            "fail_closed; call blocked"
        )


class ArgosvixPolicyViolationError(Exception):
    """Raised when a call is blocked by a policy gate violation (model allowlist / PII / secret)."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(
            f"[argosvix] policy gate: {detail}; call blocked before the provider request"
        )
        self.reason = reason
        self.detail = detail


def _finite(value: Any) -> float | None:
    """Convert only finite numbers to float (NaN / Infinity / non-numeric values become None)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _tag_spend_key(tag_key: str, tag_value: str) -> str:
    """Local spend key for a tag gate (JSON-encoded like the TS SDK for unambiguous concatenation)."""
    return json.dumps([tag_key, tag_value])


class BudgetGate:
    """Budget gate: fetching, caching, and local evaluation."""

    def __init__(self, config: ArgosvixConfig) -> None:
        self._config = config
        self._lock = threading.Lock()
        self._fetched_at: float | None = None
        self._ttl_seconds: float = DEFAULT_TTL_SECONDS
        self._gate: dict[str, Any] | None = None
        self._policy: dict[str, Any] | None = None
        self._spent_usd: float = 0.0
        # Project gate matching this client's config.project_id, plus its current-month spend.
        self._project_gate: dict[str, Any] | None = None
        self._project_spent_usd: float = 0.0
        # Per-tag gates (list) and per-tag local spend (key = json([tagKey, tagValue])).
        self._tag_gates: list[dict[str, Any]] = []
        self._tag_local_spend: dict[str, float] = {}
        self._local_spend_usd: float = 0.0
        self._refreshing = False
        self._last_attempt: float | None = None
        self._last_attempt_failed = False
        self._warned_endpoint = False
        self._warned_no_policy = False

    @property
    def _active(self) -> bool:
        return (
            (
                getattr(self._config, "budget_gate", False) is True
                or getattr(self._config, "policy_gate", False) is True
            )
            and self._config.disabled is not True
            and isinstance(self._config.api_key, str)
            and len(self._config.api_key) > 0
        )

    def note_spend(self, cost_usd: float) -> None:
        """Called from recorder.record(). Local spend correction within the TTL window.

        Tag gates are matched against config.tags: every call from this client carries
        config.tags, so all calls accumulate against any matching tag gate."""
        if getattr(self._config, "budget_gate", False) is not True or not self._active:
            return
        if isinstance(cost_usd, (int, float)) and math.isfinite(cost_usd) and cost_usd > 0:
            tags = getattr(self._config, "tags", None)
            with self._lock:
                self._local_spend_usd += float(cost_usd)
                if isinstance(tags, dict):
                    for tg in self._tag_gates:
                        if tags.get(tg.get("tagKey")) == tg.get("tagValue"):
                            k = _tag_spend_key(tg["tagKey"], tg["tagValue"])
                            self._tag_local_spend[k] = self._tag_local_spend.get(k, 0.0) + float(cost_usd)

    def check(self, *, model: str | None = None, payload: Any = None) -> None:
        """Enforcement right before an LLM call (sync). Raises on a violation, otherwise passes through."""
        if not self._active:
            return
        if self._should_fetch_sync():
            self._fetch_single_flight()
        self._evaluate(model=model, payload=payload)

    async def check_async(self, *, model: str | None = None, payload: Any = None) -> None:
        """For async wrappers. Offloads to a thread only when a refresh is needed."""
        if not self._active:
            return
        if self._should_fetch_sync():
            await asyncio.to_thread(self._fetch_single_flight)
        self._evaluate(model=model, payload=payload)

    def _should_fetch_sync(self) -> bool:
        """Whether a synchronous fetch is required.

        - No snapshot: required (first fetch; backoff / single-flight are applied
          inside _fetch_single_flight).
        - Snapshot present and fresh: not required.
        - Snapshot present but stale:
            - fail_closed gate: required (accuracy of stale blocking takes priority).
            - fail_open: stale-while-revalidate (refresh on a background thread while
              the hot path evaluates immediately against the stale values).
        """
        with self._lock:
            if self._fetched_at is None:
                return True
            age = time.monotonic() - self._fetched_at
            if 0 <= age < self._ttl_seconds:
                return False
            gate = self._gate
            policy = self._policy
            project_gate = self._project_gate
            tag_gates = list(self._tag_gates)
        if (
            (gate is not None and gate.get("enforceMode") == "fail_closed")
            or (project_gate is not None and project_gate.get("enforceMode") == "fail_closed")
            or any(tg.get("enforceMode") == "fail_closed" for tg in tag_gates)
            or (policy is not None and policy.get("enforceMode") == "fail_closed")
        ):
            return True
        # fail_open: kick off a background refresh and return False immediately.
        self._spawn_background_refresh()
        return False

    def _spawn_background_refresh(self) -> None:
        with self._lock:
            if self._refreshing or not self._attempt_allowed_locked():
                return
        t = threading.Thread(target=self._fetch_single_flight, daemon=True)
        t.start()

    def _attempt_allowed_locked(self) -> bool:
        """If the last fetch failed, do not retry until FAILURE_RETRY_SECONDS has elapsed."""
        if self._last_attempt is None or not self._last_attempt_failed:
            return True
        return time.monotonic() - self._last_attempt >= FAILURE_RETRY_SECONDS

    def _fetch_single_flight(self) -> None:
        """Fetch with single-flight and backoff. Only the first thread performs the actual fetch."""
        with self._lock:
            if self._refreshing or not self._attempt_allowed_locked():
                # Another thread is fetching, or we are inside the backoff window:
                # evaluate against the current snapshot.
                return
            self._refreshing = True
            self._last_attempt = time.monotonic()
        try:
            self._fetch_once()
        finally:
            with self._lock:
                self._refreshing = False

    def _evaluate(self, *, model: str | None = None, payload: Any = None) -> None:
        with self._lock:
            fetched_at = self._fetched_at
            ttl = self._ttl_seconds
            gate = self._gate
            policy = self._policy
            spent = self._spent_usd + self._local_spend_usd
            project_gate = self._project_gate
            project_spent = self._project_spent_usd + self._local_spend_usd
            tag_gates = list(self._tag_gates)
            tag_local = dict(self._tag_local_spend)
            attempt_failed = self._last_attempt_failed

        if fetched_at is None:
            # Never fetched: the server-side enforce mode is unknown.
            # Policy-gate-only configurations also get a strict cold-start opt-in
            # (policy_gate_fail_closed), mirroring policyGateFailClosed in the TS SDK.
            if (
                getattr(self._config, "budget_gate_fail_closed", False) is True
                or getattr(self._config, "policy_gate_fail_closed", False) is True
            ) and attempt_failed:
                raise ArgosvixBudgetGateUnavailableError()
            return

        age = time.monotonic() - fetched_at
        unknown_stale = age < 0 or age > ttl * MAX_STALE_MULTIPLIER

        if getattr(self._config, "budget_gate", False) is True and gate is not None:
            if unknown_stale and gate.get("enforceMode") == "fail_closed":
                raise ArgosvixBudgetGateUnavailableError()
            limit = _finite(gate.get("monthlyLimitUsd"))
            if limit is not None and spent >= limit:
                raise ArgosvixBudgetExceededError(spent, limit)

        # The project gate is also evaluated with AND semantics (the strictest limit wins).
        # Every call from this client belongs to config.project_id, so local_spend is
        # already included in the project spend as well.
        if getattr(self._config, "budget_gate", False) is True and project_gate is not None:
            if unknown_stale and project_gate.get("enforceMode") == "fail_closed":
                raise ArgosvixBudgetGateUnavailableError()
            plimit = _finite(project_gate.get("monthlyLimitUsd"))
            if plimit is not None and project_spent >= plimit:
                raise ArgosvixBudgetExceededError(project_spent, plimit)

        # Tag gates matching config.tags are evaluated with AND semantics.
        if getattr(self._config, "budget_gate", False) is True and tag_gates:
            tags = getattr(self._config, "tags", None)
            if isinstance(tags, dict):
                for tg in tag_gates:
                    if tags.get(tg.get("tagKey")) != tg.get("tagValue"):
                        continue
                    if unknown_stale and tg.get("enforceMode") == "fail_closed":
                        raise ArgosvixBudgetGateUnavailableError()
                    tlimit = _finite(tg.get("monthlyLimitUsd"))
                    k = _tag_spend_key(tg["tagKey"], tg["tagValue"])
                    tag_spent = _finite(tg.get("spentUsd")) or 0.0
                    tag_spent += tag_local.get(k, 0.0)
                    if tlimit is not None and tag_spent >= tlimit:
                        raise ArgosvixBudgetExceededError(tag_spent, tlimit)

        if getattr(self._config, "policy_gate", False) is True and policy is not None:
            if unknown_stale and policy.get("enforceMode") == "fail_closed":
                raise ArgosvixBudgetGateUnavailableError()
            self._evaluate_policy(policy, model=model, payload=payload)

    @staticmethod
    def _evaluate_policy(
        policy: dict[str, Any], *, model: str | None, payload: Any
    ) -> None:
        """Local evaluation of the policy gate (model allowlist / PII / secrets)."""
        effective_model = model
        if effective_model is None and isinstance(payload, dict):
            m = payload.get("model")
            if isinstance(m, str):
                effective_model = m

        allow = policy.get("allow")
        if isinstance(allow, set) and allow:
            if isinstance(effective_model, str) and effective_model:
                if canonicalize_model_name(effective_model) not in allow:
                    # The model name can be an arbitrary string from the payload,
                    # so sanitize it before including it in the message.
                    safe_model = sanitize_model_for_message(effective_model)
                    raise ArgosvixPolicyViolationError(
                        "model_not_allowed",
                        'model "' + safe_model + '" is not in the configured allowlist',
                    )
            elif policy.get("enforceMode") == "fail_closed":
                # When an allowlist is configured but the model cannot be resolved:
                # fail_open passes the call through as before (the default forbids
                # false positives), but fail_closed blocks it under the strict
                # semantics "stop any call that cannot be checked against the allowlist".
                raise ArgosvixPolicyViolationError(
                    "model_not_allowed",
                    "request model could not be resolved to check against the allowlist (fail_closed)",
                )

        if (policy.get("blockPii") or policy.get("blockSecrets")) and payload is not None:
            hit = scan_policy_violation(
                payload,
                pii=bool(policy.get("blockPii")),
                secrets=bool(policy.get("blockSecrets")),
            )
            if hit is not None:
                noun = (
                    "a credential-like token" if hit.kind == "secret" else "PII"
                )
                raise ArgosvixPolicyViolationError(
                    "secret_detected" if hit.kind == "secret" else "pii_detected",
                    f"request payload contains {noun} ({hit.pattern}) at "
                    f'{hit.path or "payload"} ("{hit.snippet}")',
                )

    def _gate_endpoint(self) -> str | None:
        """Resolve the gate endpoint. When it cannot be derived from a custom endpoint,
        disable the gate instead of falling back to production."""
        override = getattr(self._config, "gate_endpoint", None)
        if isinstance(override, str) and override:
            return override
        endpoint = self._config.endpoint
        if isinstance(endpoint, str) and endpoint:
            if endpoint.endswith(INGEST_SUFFIX):
                return endpoint[: -len(INGEST_SUFFIX)] + "/v1/gate/config"
            if not self._warned_endpoint:
                self._warned_endpoint = True
                logger.warning(
                    "argosvix budget gate: cannot derive gate endpoint from custom "
                    "ingest endpoint; set gate_endpoint explicitly. "
                    "Gate enforcement is disabled."
                )
            return None
        return DEFAULT_GATE_ENDPOINT

    def _fetch_once(self) -> None:
        url = self._gate_endpoint()
        if url is None:
            with self._lock:
                self._last_attempt_failed = True
            return
        # To avoid dropping spend recorded via note_spend during the fetch, capture
        # the accumulated amount at fetch start and subtract only that delta on success.
        with self._lock:
            local_at_start = self._local_spend_usd
            tag_local_at_start = dict(self._tag_local_spend)
        try:
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {self._config.api_key}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
                if resp.status != 200:
                    with self._lock:
                        self._last_attempt_failed = True
                    return  # keep the previous snapshot
                body = json.loads(resp.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            # The gate fetch must never break the host call, no matter the exception
            # (this also guards against leaks like http.client.BadStatusLine).
            logger.debug("argosvix budget gate: fetch failed", exc_info=True)
            with self._lock:
                self._last_attempt_failed = True
            return

        # Prefer the /v1/gate/config shape { budget: {...}, policy: {...}, ttlSeconds },
        # but also accept the legacy /v1/gate/budget shape { gates, spentUsdThisMonth, ttlSeconds }.
        root = body if isinstance(body, dict) else {}
        budget_part = root.get("budget") if isinstance(root.get("budget"), dict) else root
        policy_part = root.get("policy") if isinstance(root.get("policy"), dict) else None
        if (
            getattr(self._config, "policy_gate", False) is True
            and "policy" not in root
            and not self._warned_no_policy
        ):
            # When gate_endpoint points at the legacy /v1/gate/budget shape, the policy
            # cannot be fetched and enforcement would be a silent no-op, so warn once.
            self._warned_no_policy = True
            logger.warning(
                "argosvix policy gate: gate endpoint response has no policy section; "
                "point gate_endpoint at /v1/gate/config to enable policy enforcement."
            )

        gates = budget_part.get("gates")
        account_gate: dict[str, Any] | None = None
        if isinstance(gates, list):
            for g in gates:
                if not isinstance(g, dict) or g.get("projectId") is not None:
                    continue
                if g.get("enabled") is not True:
                    continue
                limit = _finite(g.get("monthlyLimitUsd"))
                if limit is None:
                    continue
                account_gate = {
                    "monthlyLimitUsd": limit,
                    "enforceMode": "fail_closed"
                    if g.get("enforceMode") == "fail_closed"
                    else "fail_open",
                }
                break

        policy_snapshot: dict[str, Any] | None = None
        if policy_part is not None and policy_part.get("enabled") is True:
            allow_raw = policy_part.get("modelAllowlist")
            # Keep the allowlist in canonical form (leading "models/" stripped).
            # Legacy Gemini model_name values look like "models/gemini-pro", which
            # previously caused a drift where only one of the TS SDK (which uses the
            # input as-is) and the Python SDK would block.
            allow = (
                {canonicalize_model_name(m) for m in allow_raw if isinstance(m, str)}
                if isinstance(allow_raw, list)
                else None
            )
            policy_snapshot = {
                "allow": allow if allow else None,
                "blockPii": policy_part.get("blockPii") is True,
                "blockSecrets": policy_part.get("blockSecrets") is True,
                "enforceMode": "fail_closed"
                if policy_part.get("enforceMode") == "fail_closed"
                else "fail_open",
            }

        # Resolve this client's project gate (only when config.project_id is set).
        project_id = getattr(self._config, "project_id", None)
        project_id = project_id if isinstance(project_id, str) and project_id else None
        project_gate: dict[str, Any] | None = None
        if project_id is not None and isinstance(gates, list):
            for g in gates:
                if not isinstance(g, dict) or g.get("projectId") != project_id:
                    continue
                if g.get("enabled") is not True:
                    continue
                limit = _finite(g.get("monthlyLimitUsd"))
                if limit is None:
                    continue
                project_gate = {
                    "monthlyLimitUsd": limit,
                    "enforceMode": "fail_closed"
                    if g.get("enforceMode") == "fail_closed"
                    else "fail_open",
                }
                break
        by_project = budget_part.get("spentUsdByProject")
        project_spent = (
            _finite(by_project.get(project_id))
            if project_id is not None and isinstance(by_project, dict)
            else None
        )

        # Resolve per-tag gates and match them against spentUsdByTag.
        by_tag = budget_part.get("spentUsdByTag")
        by_tag_list = by_tag if isinstance(by_tag, list) else []

        def _tag_spent(tk: str, tv: str) -> float:
            for e in by_tag_list:
                if isinstance(e, dict) and e.get("tagKey") == tk and e.get("tagValue") == tv:
                    return _finite(e.get("spentUsd")) or 0.0
            return 0.0

        tag_gates: list[dict[str, Any]] = []
        if isinstance(gates, list):
            for g in gates:
                if not isinstance(g, dict):
                    continue
                tk = g.get("tagKey")
                tv = g.get("tagValue")
                if not isinstance(tk, str) or not isinstance(tv, str):
                    continue
                if g.get("enabled") is not True:
                    continue
                limit = _finite(g.get("monthlyLimitUsd"))
                if limit is None:
                    continue
                tag_gates.append({
                    "tagKey": tk,
                    "tagValue": tv,
                    "monthlyLimitUsd": limit,
                    "enforceMode": "fail_closed"
                    if g.get("enforceMode") == "fail_closed"
                    else "fail_open",
                    "spentUsd": _tag_spent(tk, tv),
                })

        ttl = _finite(root.get("ttlSeconds", budget_part.get("ttlSeconds")))
        spent = _finite(budget_part.get("spentUsdThisMonth"))
        with self._lock:
            self._fetched_at = time.monotonic()
            self._ttl_seconds = ttl if ttl is not None and ttl > 0 else DEFAULT_TTL_SECONDS
            self._gate = account_gate
            self._policy = policy_snapshot
            self._spent_usd = spent if spent is not None else 0.0
            self._project_gate = project_gate
            self._project_spent_usd = project_spent if project_spent is not None else 0.0
            self._tag_gates = tag_gates
            self._local_spend_usd = max(0.0, self._local_spend_usd - local_at_start)
            # Per-tag local spend is also reduced by the amount captured at fetch
            # start to prevent double counting.
            for k in list(self._tag_local_spend.keys()):
                self._tag_local_spend[k] = max(
                    0.0, self._tag_local_spend[k] - tag_local_at_start.get(k, 0.0)
                )
            self._last_attempt_failed = False
