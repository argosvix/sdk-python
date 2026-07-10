"""Tests for the human approval gate SDK API (approvals.py)."""

from __future__ import annotations

import json
import urllib.error
from typing import Any

import pytest

from argosvix import (
    ArgosvixApprovalError,
    get_approval,
    request_approval,
    wait_for_approval,
)

ENDPOINT = "https://gate.test/v1/ingest"
APPROVAL_ID = "apr_0123456789abcdef0123456789abcdef"


class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


def approval_payload(status: str = "pending") -> dict[str, Any]:
    return {
        "approval": {
            "id": APPROVAL_ID,
            "action": "delete_user",
            "summary": "x",
            "metadata": None,
            "status": status,
            "expiresAt": "2099-01-01T00:00:00Z",
            "decidedAt": None,
            "decidedBy": None,
            "createdAt": "2026-06-10T00:00:00Z",
        }
    }


def test_request_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        seen["url"] = req.full_url
        seen["method"] = req.get_method()
        seen["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResponse(approval_payload())

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", fake_urlopen)
    approval = request_approval(
        api_key="argk_test",
        action="delete_user",
        summary="x",
        timeout_seconds=600,
        endpoint=ENDPOINT,
    )
    assert approval["status"] == "pending"
    assert seen["url"] == "https://gate.test/v1/gate/approvals"
    assert seen["method"] == "POST"
    assert seen["body"]["timeoutSeconds"] == 600


def test_get_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        return FakeResponse(approval_payload("approved"))

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", fake_urlopen)
    approval = get_approval(
        api_key="argk_test", approval_id=APPROVAL_ID, endpoint=ENDPOINT
    )
    assert approval["status"] == "approved"


def test_4xx_raises_with_status(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(
            req.full_url, 403, "Forbidden", None, None  # type: ignore[arg-type]
        )

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(ArgosvixApprovalError) as exc:
        request_approval(
            api_key="argk_test", action="x", summary="y", endpoint=ENDPOINT
        )
    assert exc.value.status == 403


def test_wait_for_approval_polls_to_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        calls["n"] += 1
        return FakeResponse(
            approval_payload("approved" if calls["n"] >= 3 else "pending")
        )

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("argosvix.approvals.time.sleep", lambda s: None)
    status = wait_for_approval(
        api_key="argk_test",
        approval_id=APPROVAL_ID,
        poll_interval_seconds=1,
        timeout_seconds=60,
        endpoint=ENDPOINT,
    )
    assert status == "approved"
    assert calls["n"] == 3


def test_wait_for_approval_deadline_is_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        return FakeResponse(approval_payload("pending"))

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("argosvix.approvals.time.sleep", lambda s: None)
    status = wait_for_approval(
        api_key="argk_test",
        approval_id=APPROVAL_ID,
        poll_interval_seconds=1,
        timeout_seconds=0,
        endpoint=ENDPOINT,
    )
    assert status == "expired"


def test_wait_retries_5xx_and_raises_404(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def flaky_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(req.full_url, 500, "ISE", None, None)  # type: ignore[arg-type]
        return FakeResponse(approval_payload("denied"))

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", flaky_urlopen)
    monkeypatch.setattr("argosvix.approvals.time.sleep", lambda s: None)
    status = wait_for_approval(
        api_key="argk_test",
        approval_id=APPROVAL_ID,
        poll_interval_seconds=1,
        timeout_seconds=60,
        endpoint=ENDPOINT,
    )
    assert status == "denied"

    def notfound_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(req.full_url, 404, "NF", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr("argosvix.approvals.urllib.request.urlopen", notfound_urlopen)
    with pytest.raises(ArgosvixApprovalError):
        wait_for_approval(
            api_key="argk_test",
            approval_id=APPROVAL_ID,
            poll_interval_seconds=1,
            timeout_seconds=60,
            endpoint=ENDPOINT,
        )
