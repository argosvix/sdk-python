"""Unit + wrap integration tests for the runtime budget gate (budget_gate.py).

HTTP to the backend is faked by monkeypatching urllib.request.urlopen.
Verifies the same semantics as the TypeScript SDK's budgetGate.test.ts.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
from typing import Any

import pytest

from argosvix import (
    ArgosvixBudgetExceededError,
    ArgosvixBudgetGateUnavailableError,
    ArgosvixConfig,
    ArgosvixPolicyViolationError,
    get_recorder,
    wrap,
)
from argosvix.budget_gate import BudgetGate

GATE_URL = "https://gate.test/v1/gate/budget"


class FakeResponse:
    status = 200

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


def gate_payload(
    *,
    limit_usd: float = 100.0,
    spent_usd: float = 0.0,
    enforce_mode: str = "fail_open",
    enabled: bool = True,
    no_gate: bool = False,
    ttl_seconds: float = 60,
) -> dict[str, Any]:
    return {
        "gates": []
        if no_gate
        else [
            {
                "id": "bg_1",
                "projectId": None,
                "monthlyLimitUsd": limit_usd,
                "enforceMode": enforce_mode,
                "enabled": enabled,
            }
        ],
        "spentUsdThisMonth": spent_usd,
        "monthStart": "2026-06-01T00:00:00.000Z",
        "ttlSeconds": ttl_seconds,
    }


def active_config(**extra: Any) -> ArgosvixConfig:
    return ArgosvixConfig(
        api_key="argosvix_live_test",
        budget_gate=True,
        gate_endpoint=GATE_URL,
        **extra,
    )


def install_fake_urlopen(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any] | Exception
) -> list[str]:
    """Fake the budget_gate module's urlopen and record the called URLs."""
    calls: list[str] = []

    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        calls.append(url)
        if isinstance(payload, Exception):
            raise payload
        return FakeResponse(payload)

    monkeypatch.setattr("argosvix.budget_gate.urllib.request.urlopen", fake_urlopen)
    return calls


def test_not_opted_in_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = install_fake_urlopen(monkeypatch, gate_payload())
    gate = BudgetGate(ArgosvixConfig(api_key="argosvix_live_test"))
    gate.check()
    assert calls == []


def test_no_api_key_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = install_fake_urlopen(monkeypatch, gate_payload())
    gate = BudgetGate(ArgosvixConfig(budget_gate=True))
    gate.check()
    assert calls == []


def test_exceeded_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=10, spent_usd=10.5))
    gate = BudgetGate(active_config())
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


def test_under_limit_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=10, spent_usd=3))
    gate = BudgetGate(active_config())
    gate.check()


def test_no_gate_configured_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(no_gate=True))
    gate = BudgetGate(active_config())
    gate.check()


def test_disabled_gate_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch, gate_payload(limit_usd=10, spent_usd=99, enabled=False)
    )
    gate = BudgetGate(active_config())
    gate.check()


def test_fetch_failure_fail_open(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, urllib.error.URLError("network down"))
    gate = BudgetGate(active_config())
    gate.check()  # no raise = fail-open


def test_fetch_failure_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, urllib.error.URLError("network down"))
    gate = BudgetGate(active_config(budget_gate_fail_closed=True))
    with pytest.raises(ArgosvixBudgetGateUnavailableError):
        gate.check()


def test_ttl_cache_prevents_refetch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = install_fake_urlopen(monkeypatch, gate_payload(limit_usd=10, spent_usd=1))
    gate = BudgetGate(active_config())
    gate.check()
    gate.check()
    gate.check()
    assert len(calls) == 1


def test_note_spend_local_correction(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=1, spent_usd=0.95))
    gate = BudgetGate(active_config())
    gate.check()  # 0.95 < 1, passes
    gate.note_spend(0.1)  # local correction brings it to 1.05
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


def test_check_async(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=10, spent_usd=11))
    gate = BudgetGate(active_config())

    async def run() -> None:
        await gate.check_async()

    with pytest.raises(ArgosvixBudgetExceededError):
        asyncio.run(run())


def test_bearer_header(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def fake_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        return FakeResponse(gate_payload(no_gate=True))

    monkeypatch.setattr("argosvix.budget_gate.urllib.request.urlopen", fake_urlopen)
    gate = BudgetGate(active_config())
    gate.check()
    assert seen["url"] == GATE_URL
    assert seen["auth"] == "Bearer argosvix_live_test"


# ----------------------------------------------------------------------
# wrap integration (fake OpenAI client, same pattern as test_wrap.py)
# ----------------------------------------------------------------------


class FakeUsage:
    def __init__(self) -> None:
        self.prompt_tokens = 10
        self.completion_tokens = 5
        self.total_tokens = 15


class FakeChatCompletion:
    def __init__(self, model: str) -> None:
        self.model = model
        self.usage = FakeUsage()


class FakeCompletions:
    def __init__(self) -> None:
        self.call_count = 0

    def create(self, **kwargs: Any) -> FakeChatCompletion:
        self.call_count += 1
        return FakeChatCompletion(model=kwargs["model"])


class FakeChat:
    def __init__(self) -> None:
        self.completions = FakeCompletions()


class OpenAI:
    """Fake OpenAI client (detected as openai via the constructor name)."""

    def __init__(self) -> None:
        self.chat = FakeChat()


def test_wrap_blocks_before_provider_call(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=5, spent_usd=9))
    client = OpenAI()
    completions = client.chat.completions
    wrap(client, active_config())
    with pytest.raises(ArgosvixBudgetExceededError):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
        )
    # The provider's original method is never called (pre-execution enforcement).
    assert completions.call_count == 0
    # A blocked call is also observed as an error record.
    recorder = get_recorder(client)
    assert recorder is not None
    assert len(recorder._buffer) == 1
    assert "budget gate" in (recorder._buffer[0].error or "")


def test_wrap_passes_under_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=100, spent_usd=1))
    client = OpenAI()
    completions = client.chat.completions
    wrap(client, active_config())
    resp = client.chat.completions.create(
        model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
    )
    assert resp.model == "gpt-5.5"
    assert completions.call_count == 1


# ----------------------------------------------------------------------
# Robustness verification (backoff / single-flight / exception coverage / NaN / stream record)
# ----------------------------------------------------------------------


def test_fetch_failure_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """After a failed fetch, no retry happens until FAILURE_RETRY_SECONDS."""
    calls = install_fake_urlopen(monkeypatch, urllib.error.URLError("down"))
    gate = BudgetGate(active_config())
    gate.check()
    gate.check()
    gate.check()
    assert len(calls) == 1


def test_http_client_exception_is_fail_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Malformed-response exceptions from http.client are also caught, staying fail-open."""
    import http.client

    install_fake_urlopen(monkeypatch, http.client.BadStatusLine("garbage"))
    gate = BudgetGate(active_config())
    gate.check()  # no exception leaks = fail-open


def test_single_flight_under_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    """Concurrent checks perform only one fetch (single-flight)."""
    import threading as th

    started = th.Event()
    release = th.Event()
    calls: list[str] = []

    def slow_urlopen(req: Any, timeout: float | None = None) -> FakeResponse:
        calls.append(req.full_url)
        started.set()
        release.wait(timeout=5)
        return FakeResponse(gate_payload(limit_usd=100, spent_usd=1))

    monkeypatch.setattr("argosvix.budget_gate.urllib.request.urlopen", slow_urlopen)
    gate = BudgetGate(active_config())
    t1 = th.Thread(target=gate.check)
    t1.start()
    started.wait(timeout=5)
    # Subsequent checks during the fetch return immediately without fetching
    # (no snapshot = fail-open).
    gate.check()
    gate.check()
    release.set()
    t1.join(timeout=5)
    assert len(calls) == 1


def test_nan_payload_does_not_break_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server response containing NaN / Infinity must not silently disable the gate."""
    payload = gate_payload(limit_usd=10, spent_usd=0)
    payload["spentUsdThisMonth"] = float("nan")
    payload["gates"][0]["monthlyLimitUsd"] = float("inf")
    install_fake_urlopen(monkeypatch, payload)
    gate = BudgetGate(active_config())
    gate.check()  # NaN/inf are rejected; treated as no gate and passed through (no exception)


def test_endpoint_derivation_keeps_path_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate URL is derived preserving the ingest endpoint's path prefix."""
    calls = install_fake_urlopen(monkeypatch, gate_payload(no_gate=True))
    cfg = ArgosvixConfig(
        api_key="argosvix_live_test",
        budget_gate=True,
        endpoint="https://proxy.corp.example/argosvix/v1/ingest",
    )
    gate = BudgetGate(cfg)
    gate.check()
    assert calls == ["https://proxy.corp.example/argosvix/v1/gate/config"]


def test_underivable_endpoint_disables_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """An underivable custom endpoint never falls back to production."""
    calls = install_fake_urlopen(monkeypatch, gate_payload(no_gate=True))
    cfg = ArgosvixConfig(
        api_key="argosvix_live_test",
        budget_gate=True,
        endpoint="https://proxy.corp.example/custom-path",
    )
    gate = BudgetGate(cfg)
    gate.check()
    assert calls == []


def test_stream_bypass_records_blocked_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """A block on the stream path also leaves an error record."""
    install_fake_urlopen(monkeypatch, gate_payload(limit_usd=5, spent_usd=9))
    client = OpenAI()
    completions = client.chat.completions
    wrap(client, active_config())
    with pytest.raises(ArgosvixBudgetExceededError):
        client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "hi"}],
            stream=True,
        )
    assert completions.call_count == 0
    recorder = get_recorder(client)
    assert recorder is not None
    assert len(recorder._buffer) == 1
    assert "budget gate" in (recorder._buffer[0].error or "")


# ----------------------------------------------------------------------
# Policy gate
# ----------------------------------------------------------------------


def config_payload(
    *,
    allowlist: list[str] | None = None,
    block_pii: bool = False,
    block_secrets: bool = False,
    enabled: bool = True,
    enforce_mode: str = "fail_open",
    budget_limit: float | None = None,
    budget_spent: float = 0.0,
) -> dict[str, Any]:
    return {
        "budget": {
            "gates": []
            if budget_limit is None
            else [
                {
                    "id": "bg_1",
                    "projectId": None,
                    "monthlyLimitUsd": budget_limit,
                    "enforceMode": "fail_open",
                    "enabled": True,
                }
            ],
            "spentUsdThisMonth": budget_spent,
            "monthStart": "2026-06-01T00:00:00.000Z",
        },
        "policy": {
            "id": "pg_1",
            "modelAllowlist": allowlist,
            "blockPii": block_pii,
            "blockSecrets": block_secrets,
            "enforceMode": enforce_mode,
            "enabled": enabled,
        },
        "ttlSeconds": 60,
    }


def policy_config(**extra: Any) -> ArgosvixConfig:
    return ArgosvixConfig(
        api_key="argosvix_live_test",
        policy_gate=True,
        gate_endpoint=GATE_URL,
        **extra,
    )


def test_policy_model_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["gpt-5.5"]))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(model="gpt-4o-mini", payload={"model": "gpt-4o-mini"})
    assert exc.value.reason == "model_not_allowed"
    gate.check(model="gpt-5.5", payload={"model": "gpt-5.5"})  # passes


def test_policy_models_prefix_canonicalized(monkeypatch: pytest.MonkeyPatch) -> None:
    # The "models/" prefix is canonicalized on both the allowlist and candidate sides for matching.
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["gemini-pro"]))
    gate = BudgetGate(policy_config())
    gate.check(model="models/gemini-pro")  # passes (legacy model_name form)

    install_fake_urlopen(monkeypatch, config_payload(allowlist=["models/gemini-pro"]))
    gate2 = BudgetGate(policy_config())
    gate2.check(model="gemini-pro")  # passes (allowlist entry carries the prefix)
    with pytest.raises(ArgosvixPolicyViolationError):
        gate2.check(model="models/gemini-flash")


def test_policy_gate_fail_closed_cold_start(monkeypatch: pytest.MonkeyPatch) -> None:
    # policy_gate_fail_closed: a cold-start fetch failure blocks.
    install_fake_urlopen(monkeypatch, OSError("network down"))
    gate = BudgetGate(policy_config(policy_gate_fail_closed=True))
    with pytest.raises(ArgosvixBudgetGateUnavailableError):
        gate.check(model="gpt-5.5")


def test_policy_block_pii_ipv6(monkeypatch: pytest.MonkeyPatch) -> None:
    # Detects IPv6 (full form plus ::-compressed forms with 2+ left groups) while not
    # matching times / C++ namespaces / MAC addresses (maintaining the no-false-positives policy).
    install_fake_urlopen(monkeypatch, config_payload(block_pii=True))
    gate = BudgetGate(policy_config())
    for addr in ["2001:0db8:85a3:0000:0000:8a2e:0370:7334", "2001:db8::1"]:
        with pytest.raises(ArgosvixPolicyViolationError) as exc:
            gate.check(
                payload={
                    "model": "gpt-5.5",
                    "messages": [{"role": "user", "content": f"client ip {addr}"}],
                }
            )
        assert exc.value.reason == "pii_detected"
    for legit in [
        "log shows 12:34:56 error spike",
        "use std::vector and absl::flat_hash_map",
        "device 00:1A:2B:3C:4D:5E rebooted",
    ]:
        gate.check(
            payload={"model": "gpt-5.5", "messages": [{"role": "user", "content": legit}]}
        )


def test_policy_model_from_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["gpt-5.5"]))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError):
        gate.check(payload={"model": "claude-fable-5"})


def test_policy_model_unresolved_fail_closed_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Allowlist configured + model unresolvable: fail_closed blocks.
    install_fake_urlopen(
        monkeypatch,
        config_payload(allowlist=["gpt-5.5"], enforce_mode="fail_closed"),
    )
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(payload={"messages": [{"role": "user", "content": "hi"}]})
    assert exc.value.reason == "model_not_allowed"


def test_policy_model_unresolved_fail_open_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Allowlist configured + model unresolvable: fail_open passes through as before.
    install_fake_urlopen(
        monkeypatch,
        config_payload(allowlist=["gpt-5.5"], enforce_mode="fail_open"),
    )
    gate = BudgetGate(policy_config())
    gate.check(payload={"messages": [{"role": "user", "content": "hi"}]})  # passes


def test_policy_block_pii(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(block_pii=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [{"role": "user", "content": "mail to alice@example.com"}],
            }
        )
    assert exc.value.reason == "pii_detected"
    gate.check(payload={"model": "gpt-5.5", "messages": [{"role": "user", "content": "hello"}]})


def test_policy_block_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(block_secrets=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [
                    {"role": "user", "content": "key is sk-abcdefghijklmnopqrstuvwx1234"}
                ],
            }
        )
    assert exc.value.reason == "secret_detected"


def test_policy_disabled_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch, config_payload(allowlist=["only-this"], enabled=False)
    )
    gate = BudgetGate(policy_config())
    gate.check(model="anything", payload={"model": "anything"})


def test_policy_not_opted_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """With only budget_gate opted in, the policy settings are not evaluated even if present."""
    install_fake_urlopen(
        monkeypatch,
        config_payload(allowlist=["only-this"], budget_limit=100, budget_spent=1),
    )
    gate = BudgetGate(active_config())
    gate.check(model="other", payload={"model": "other"})


def test_budget_not_opted_in_policy_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """With only policy_gate opted in, only the policy is evaluated even when the budget is exceeded."""
    install_fake_urlopen(
        monkeypatch,
        config_payload(allowlist=["gpt-5.5"], budget_limit=1, budget_spent=99),
    )
    gate = BudgetGate(policy_config())
    gate.check(model="gpt-5.5", payload={"model": "gpt-5.5"})


def test_both_gates_opted_in(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch,
        config_payload(allowlist=["gpt-5.5"], budget_limit=1, budget_spent=99),
    )
    gate = BudgetGate(policy_config(budget_gate=True))
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check(model="gpt-5.5", payload={"model": "gpt-5.5"})


def test_wrap_policy_blocks_before_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["allowed-model"]))
    client = OpenAI()
    completions = client.chat.completions
    wrap(client, policy_config())
    with pytest.raises(ArgosvixPolicyViolationError):
        client.chat.completions.create(
            model="gpt-5.5", messages=[{"role": "user", "content": "hi"}]
        )
    assert completions.call_count == 0
    recorder = get_recorder(client)
    assert recorder is not None
    assert len(recorder._buffer) == 1


# ----------------------------------------------------------------------
# False-positive prevention + Gemini legacy + sanitization
# ----------------------------------------------------------------------

LEGIT_PAYLOADS = [
    ("epoch_ms", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "event at 1765432101234 summarize"}]}),
    ("seed_string", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "use seed 12345678 for retry"}]}),
    ("time_string", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "log shows 12:34:56 error spike"}]}),
    ("uuid", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "trace 550e8400-e29b-41d4-a716-446655440000"}]}),
    ("task_id", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "see task-9f8b7c6d5e4f3a2b1c0d"}]}),
    ("numeric_fields", {"model": "gpt-5.5", "seed": 1765432101234, "max_tokens": 4096, "messages": [{"role": "user", "content": "hi"}]}),
    ("luhn_fail_13", {"model": "gpt-5.5", "messages": [{"role": "user", "content": "order id 1234567890123"}]}),
    ("base64_data_url", {"model": "gpt-5.5", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + "sk" * 3000}}]}]}),
]


@pytest.mark.parametrize("label,payload", LEGIT_PAYLOADS)
def test_policy_negative_corpus(
    monkeypatch: pytest.MonkeyPatch, label: str, payload: dict[str, Any]
) -> None:
    """Legitimate payloads are never blocked."""
    install_fake_urlopen(
        monkeypatch, config_payload(block_pii=True, block_secrets=True)
    )
    gate = BudgetGate(policy_config())
    gate.check(payload=payload)  # no raise


def test_policy_blocks_luhn_valid_card(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(block_pii=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [
                    {"role": "user", "content": "card 4111-1111-1111-1111 expires"}
                ],
            }
        )
    assert exc.value.reason == "pii_detected"


def test_policy_blocks_card_across_newline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A card number inside text with real newlines (independent of JSON escaping)."""
    install_fake_urlopen(monkeypatch, config_payload(block_pii=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError):
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [{"role": "user", "content": "card:\n4111 1111 1111 1111"}],
            }
        )


def test_anthropic_key_reported_correctly(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(block_secrets=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [
                    {"role": "user", "content": "key sk-ant-abcdefghijklmnopqrstuv"}
                ],
            }
        )
    assert "anthropic_api_key" in exc.value.detail


def test_violation_detail_has_path_not_plaintext(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_urlopen(monkeypatch, config_payload(block_pii=True))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(
            payload={
                "model": "gpt-5.5",
                "messages": [{"role": "user", "content": "mail alice@example.com"}],
            }
        )
    assert "messages[0].content" in exc.value.detail
    assert "alice@example.com" not in exc.value.detail


def test_model_not_allowed_sanitizes_model(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["gpt-5.5"]))
    gate = BudgetGate(policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        gate.check(model="secret prompt body <script>", payload={})
    assert "secret prompt body" not in exc.value.detail
    assert "<script>" not in exc.value.detail


def test_gemini_legacy_uses_model_name_not_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the legacy GenerativeModel, the prompt is never treated as the model."""
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["gemini-pro"]))

    class GenerativeModel:
        def __init__(self) -> None:
            self.model_name = "gemini-pro"
            self.calls = 0

        def generate_content(self, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return type("R", (), {"usage_metadata": None})()

    model = GenerativeModel()
    wrap(model, policy_config())
    # On the allowlist (model_name is what gets evaluated), so it passes regardless
    # of the prompt body.
    model.generate_content("totally arbitrary prompt body that is not a model name")
    assert model.calls == 1


def test_gemini_legacy_blocks_disallowed_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_urlopen(monkeypatch, config_payload(allowlist=["other-model"]))

    class GenerativeModel:
        def __init__(self) -> None:
            self.model_name = "gemini-pro"
            self.calls = 0

        def generate_content(self, *args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return type("R", (), {"usage_metadata": None})()

    model = GenerativeModel()
    wrap(model, policy_config())
    with pytest.raises(ArgosvixPolicyViolationError) as exc:
        model.generate_content("hello")
    assert model.calls == 0
    assert "gemini-pro" in exc.value.detail


# --- Per-project budget gates --------------------------------------------

_PROJ = "proj_" + "a" * 32


def project_gate_payload(
    *,
    account_limit: float = 1000.0,
    account_spent: float = 0.0,
    project_limit: float = 10.0,
    project_spent: float = 0.0,
    project_enforce: str = "fail_open",
) -> dict[str, Any]:
    return {
        "gates": [
            {
                "id": "bg_acct",
                "projectId": None,
                "monthlyLimitUsd": account_limit,
                "enforceMode": "fail_open",
                "enabled": True,
            },
            {
                "id": "bg_proj",
                "projectId": _PROJ,
                "monthlyLimitUsd": project_limit,
                "enforceMode": project_enforce,
                "enabled": True,
            },
        ],
        "spentUsdThisMonth": account_spent,
        "spentUsdByProject": {_PROJ: project_spent},
        "monthStart": "2026-06-01T00:00:00.000Z",
        "ttlSeconds": 60,
    }


def test_project_gate_exceeded_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch,
        project_gate_payload(account_spent=5, project_limit=10, project_spent=10.5),
    )
    gate = BudgetGate(active_config(project_id=_PROJ))
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


def test_project_gate_under_limit_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, project_gate_payload(project_limit=10, project_spent=3))
    gate = BudgetGate(active_config(project_id=_PROJ))
    gate.check()


def test_project_gate_ignored_without_project_id(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch,
        project_gate_payload(account_limit=1000, account_spent=5, project_spent=50),
    )
    gate = BudgetGate(active_config())  # no project_id set
    gate.check()


def test_project_gate_local_spend_pushes_over(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, project_gate_payload(project_limit=10, project_spent=9.5))
    gate = BudgetGate(active_config(project_id=_PROJ))
    gate.check()  # 9.5 < 10
    gate.note_spend(0.6)  # 10.1
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


def test_account_gate_still_blocks_with_project(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(
        monkeypatch,
        project_gate_payload(account_limit=10, account_spent=10.5, project_limit=1000, project_spent=1),
    )
    gate = BudgetGate(active_config(project_id=_PROJ))
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


# --- Per-tag budget gates -------------------------------------------------

def tag_gate_payload(
    *,
    tag_key: str = "service",
    tag_value: str = "checkout",
    tag_limit: float = 10.0,
    tag_spent: float = 0.0,
    tag_enforce: str = "fail_open",
) -> dict[str, Any]:
    return {
        "gates": [
            {"id": "bg_acct", "projectId": None, "tagKey": None, "tagValue": None,
             "monthlyLimitUsd": 1000, "enforceMode": "fail_open", "enabled": True},
            {"id": "bg_tag", "projectId": None, "tagKey": tag_key, "tagValue": tag_value,
             "monthlyLimitUsd": tag_limit, "enforceMode": tag_enforce, "enabled": True},
        ],
        "spentUsdThisMonth": 5,
        "spentUsdByProject": {},
        "spentUsdByTag": [{"tagKey": tag_key, "tagValue": tag_value, "spentUsd": tag_spent}],
        "monthStart": "2026-06-01T00:00:00.000Z",
        "ttlSeconds": 60,
    }


def test_tag_gate_exceeded_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, tag_gate_payload(tag_limit=10, tag_spent=10.5))
    gate = BudgetGate(active_config(tags={"service": "checkout"}))
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()


def test_tag_gate_under_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, tag_gate_payload(tag_limit=10, tag_spent=3))
    gate = BudgetGate(active_config(tags={"service": "checkout"}))
    gate.check()


def test_tag_gate_not_matching_tag_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, tag_gate_payload(tag_limit=10, tag_spent=50))
    gate = BudgetGate(active_config(tags={"service": "search"}))
    gate.check()


def test_tag_gate_no_tags_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, tag_gate_payload(tag_limit=10, tag_spent=50))
    gate = BudgetGate(active_config())
    gate.check()


def test_tag_gate_local_spend_pushes_over(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_urlopen(monkeypatch, tag_gate_payload(tag_limit=10, tag_spent=9.5))
    gate = BudgetGate(active_config(tags={"service": "checkout"}))
    gate.check()
    gate.note_spend(0.6)
    with pytest.raises(ArgosvixBudgetExceededError):
        gate.check()
