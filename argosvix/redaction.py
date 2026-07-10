"""PII redaction for strings sent to the Argosvix backend.

The Python SDK previously sent provider error messages to the backend without
redaction (the TS SDK already always redacts errors via recorder.sanitizeContent).
Provider error messages can contain fragments of customer prompts or end-user PII,
so error strings are redacted with the same patterns as the TS SDK before sending.
Patterns correspond to packages/sdk/src/redaction.ts.

Policy: tolerate false positives, never allow false negatives (over-redact).
"""

import re

# Full-width digits -> ASCII (so credit cards / phones / IPs typed with full-width
# digits are not missed; same policy as the TS SDK).
_FULLWIDTH = {ord("０") + i: str(i) for i in range(10)}

# Application order matters (run credit-card before my-number / phone so all digits
# get masked). Each 3-tuple is (pattern, replacement, type). The type is the category
# name in the backend's redaction_metadata and corresponds to the TS RedactionType
# (email/creditCard/myNumber/phone/ipv4/ipv6).
_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}"), "[REDACTED_EMAIL]", "email"),
    (re.compile(r"\b\d(?:[ \t\r\n.\-]*\d){12,18}\b"), "[REDACTED_CC]", "creditCard"),
    (re.compile(r"\b\d{12}\b"), "[REDACTED_MYNUMBER]", "myNumber"),
    # IPv4 goes before phone. A dotted-quad partially matches the phone regex too,
    # so placing it later would mask addresses like "192.168.10.100" as phone and skew
    # the per-type counts in the redaction metadata. The ipv4 regex is limited to
    # dotted-quads and never steals phone numbers, so moving it earlier is safe.
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[REDACTED_IPV4]", "ipv4"),
    (re.compile(r"\+?\d{1,3}[-.\s]?\(?\d{2,4}\)?[-.\s]?\d{2,4}[-.\s]?\d{3,4}"), "[REDACTED_PHONE]", "phone"),
    (re.compile(r"(?<![\w:.])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{1,4}(?![\w:.])"), "[REDACTED_IPV6]", "ipv6"),
]


def redact_pii(s: str) -> str:
    """Replace emails / card numbers / Japanese My Numbers / phone numbers / IPv4 / IPv6 with masked placeholders."""
    if not s:
        return s
    out = s.translate(_FULLWIDTH)
    for pat, repl, _type in _PATTERNS:
        out = pat.sub(repl, out)
    return out


def redact_pii_with_counts(s: str | None) -> tuple[str, dict[str, int]]:
    """Same processing as redact_pii, but also tallies the replacement count per type.

    Used for the backend's redaction_metadata JSON and the SDK-side pii_redacted flag
    (corresponds to the TS redactPiiWithCounts). Counts are taken with findall before
    sub (after replacement the text becomes a placeholder, so it is never matched twice).
    """
    if not s:
        return (s or "", {})
    out = s.translate(_FULLWIDTH)
    counts: dict[str, int] = {}
    for pat, repl, type_name in _PATTERNS:
        n = len(pat.findall(out))
        if n > 0:
            counts[type_name] = counts.get(type_name, 0) + n
        out = pat.sub(repl, out)
    return (out, counts)


def merge_redaction_counts(base: dict[str, int], addition: dict[str, int]) -> dict[str, int]:
    """Merge counts from multiple fields (prompt / completion) by addition."""
    out = dict(base)
    for k, v in addition.items():
        out[k] = out.get(k, 0) + v
    return out


def has_any_redaction(counts: dict[str, int]) -> bool:
    """Whether counts contains at least one redaction (the basis for the pii_redacted boolean)."""
    return any(v > 0 for v in counts.values())
