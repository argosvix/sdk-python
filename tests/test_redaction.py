"""PII redaction tests (parity with the TS redaction.ts)."""

from __future__ import annotations

from argosvix.redaction import redact_pii


def test_redacts_email() -> None:
    assert "[REDACTED_EMAIL]" in redact_pii("contact alice@example.com please")
    assert "alice@example.com" not in redact_pii("alice@example.com")


def test_redacts_credit_card() -> None:
    out = redact_pii("card 4111 1111 1111 1111 on file")
    assert "[REDACTED_CC]" in out
    assert "4111" not in out


def test_redacts_phone_and_ipv4() -> None:
    out = redact_pii("call 090-1234-5678 from 192.168.0.1")
    assert "[REDACTED_PHONE]" in out
    assert "[REDACTED_IPV4]" in out
    assert "192.168.0.1" not in out


def test_redacts_ipv6() -> None:
    out = redact_pii("peer fe80::1234 connected")
    assert "[REDACTED_IPV6]" in out
    assert "fe80::1234" not in out


def test_passes_through_clean_text() -> None:
    s = "rate_limit_exceeded: please retry later"
    assert redact_pii(s) == s


def test_empty() -> None:
    assert redact_pii("") == ""



def test_redact_pii_with_counts_text_matches_redact_pii() -> None:
    from argosvix.redaction import (
        has_any_redaction,
        merge_redaction_counts,
        redact_pii_with_counts,
    )

    sample = "a@b.com then a@b.com and ip 10.0.0.1"
    text, counts = redact_pii_with_counts(sample)
    assert text == redact_pii(sample)  # the replaced text matches redact_pii
    assert counts == {"email": 2, "ipv4": 1}
    assert has_any_redaction(counts) is True
    assert has_any_redaction({}) is False
    assert merge_redaction_counts({"email": 1}, {"email": 2, "ipv4": 1}) == {
        "email": 3,
        "ipv4": 1,
    }


def test_redact_pii_with_counts_empty_and_none() -> None:
    from argosvix.redaction import redact_pii_with_counts

    assert redact_pii_with_counts("") == ("", {})
    assert redact_pii_with_counts(None) == ("", {})
    assert redact_pii_with_counts("no pii here") == ("no pii here", {})
