"""SDK API for the human approval gate (port of the TypeScript approvals.ts).

Call this before an agent performs a dangerous operation (deletion, money transfer,
account cancellation, etc.): an approval request is created on the Argosvix backend
and an email notification is sent to the account owner. `wait_for_approval()` blocks
until a human approves or denies it via the dashboard (/approvals) or the email link.

- A timeout / exceeding the wait limit returns "expired" / "denied" (default-deny).
  Callers must abort the operation on anything other than "approved".
- Polling defaults to a 5-second interval plus jitter. The backend read rate limit is
  60/min per account, so roughly ~5 approvals can be awaited concurrently (excess
  requests get 429 and are retried on the next poll, which is safe but slower).

Example:
    from argosvix import request_approval, wait_for_approval

    approval = request_approval(
        api_key="argk_...",
        action="delete_user",
        summary="Delete user usr_123 (LTV $0, inactive for 90 days)",
    )
    status = wait_for_approval(api_key="argk_...", approval_id=approval["id"])
    if status != "approved":
        raise RuntimeError(f"not approved: {status}")
"""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_API_BASE = "https://ingest.argosvix.com"
INGEST_SUFFIX = "/v1/ingest"
DEFAULT_POLL_INTERVAL_SECONDS = 5.0
MIN_POLL_INTERVAL_SECONDS = 1.0
DEFAULT_WAIT_TIMEOUT_SECONDS = 3_600.0
REQUEST_TIMEOUT_SECONDS = 10.0


class ArgosvixApprovalError(Exception):
    """Permanent error from the approval API (4xx / malformed response)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(f"[argosvix] approval: {message}")
        self.status = status


def _api_base(endpoint: str | None) -> str:
    if not endpoint:
        return DEFAULT_API_BASE
    if endpoint.endswith(INGEST_SUFFIX):
        return endpoint[: -len(INGEST_SUFFIX)]
    return endpoint.rstrip("/")


def _call_api(
    api_key: str,
    endpoint: str | None,
    path: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"{_api_base(endpoint)}{path}"
    headers = {"Authorization": f"Bearer {api_key}"}
    data: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, headers=headers, method=method, data=data)
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
            message = payload.get("error") if isinstance(payload, dict) else None
        except Exception:  # noqa: BLE001
            message = None
        raise ArgosvixApprovalError(message or f"HTTP {e.code}", e.code) from e
    except Exception as e:  # noqa: BLE001
        raise ArgosvixApprovalError(f"network error: {e}") from e


def request_approval(
    *,
    api_key: str,
    action: str,
    summary: str,
    metadata: dict[str, Any] | None = None,
    timeout_seconds: int | None = None,
    endpoint: str | None = None,
) -> dict[str, Any]:
    """Create an approval request. An email notification is sent to the account owner."""
    body: dict[str, Any] = {"action": action, "summary": summary}
    if metadata is not None:
        body["metadata"] = metadata
    if timeout_seconds is not None:
        body["timeoutSeconds"] = timeout_seconds
    res = _call_api(api_key, endpoint, "/v1/gate/approvals", method="POST", body=body)
    approval = res.get("approval") if isinstance(res, dict) else None
    if not isinstance(approval, dict):
        raise ArgosvixApprovalError("unexpected response shape")
    return approval


def get_approval(
    *, api_key: str, approval_id: str, endpoint: str | None = None
) -> dict[str, Any]:
    """Fetch the current state of an approval request once."""
    res = _call_api(api_key, endpoint, f"/v1/gate/approvals/{approval_id}")
    approval = res.get("approval") if isinstance(res, dict) else None
    if not isinstance(approval, dict):
        raise ArgosvixApprovalError("unexpected response shape")
    return approval


def wait_for_approval(
    *,
    api_key: str,
    approval_id: str,
    poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
    timeout_seconds: float = DEFAULT_WAIT_TIMEOUT_SECONDS,
    endpoint: str | None = None,
) -> str:
    """Poll until approved / denied / expired and return the final status.

    Callers must not perform the operation unless "approved" is returned (default-deny).
    Exceeding the wait limit returns "expired". Transient errors (5xx / network / 429)
    are retried.
    """
    interval = max(MIN_POLL_INTERVAL_SECONDS, poll_interval_seconds)
    deadline = time.monotonic() + timeout_seconds
    while True:
        status: str | None = None
        try:
            approval = get_approval(
                api_key=api_key, approval_id=approval_id, endpoint=endpoint
            )
            s = approval.get("status")
            status = s if isinstance(s, str) else None
        except ArgosvixApprovalError as e:
            if e.status is not None and e.status != 429 and e.status < 500:
                raise
        if status is not None and status != "pending":
            return status
        if time.monotonic() >= deadline:
            return "expired"
        # Jitter (0-20%) prevents multiple agents from polling in lockstep.
        time.sleep(interval * (1.0 + 0.2 * random.random()))
