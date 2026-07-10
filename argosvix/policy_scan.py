"""Scanning used by the policy gate to decide whether to block (port of the TS SDK's policyScan.ts).

Design principles are identical to the TS side:
- "Tolerate false negatives, never allow false positives." A separate design from the
  redaction patterns.
- The scan target is not a JSON stringification of the payload but only the string
  values collected by recursively walking the object (numeric fields / bytes /
  data URLs / long whitespace-free strings are excluded).
- Card numbers require Luhn validation, phone numbers / Japanese My Numbers must be
  in delimited form, IPv4 addresses have octet value validation, and secret patterns
  have boundaries on both sides.
- On detection, the JSON path plus a masked snippet is returned (never the plaintext).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MAX_DEPTH = 8
MAX_STRINGS = 500
MAX_STRING_SCAN_CHARS = 262_144
BINARY_LIKE_MIN_CHARS = 4_096

# PII regexes are compiled with re.ASCII: Python's \d matches full-width and
# Arabic-Indic digits by default, which would diverge from TS (ASCII only) and
# produce false positives on full-width numerals.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", re.ASCII)
_CC_CANDIDATE_RE = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])", re.ASCII)
_PHONE_JP_RE = re.compile(r"(?<!\d)0\d{1,4}[- ]\d{1,4}[- ]\d{3,4}(?!\d)", re.ASCII)
_PHONE_INTL_RE = re.compile(r"(?<![\dA-Za-z])\+\d{1,3}[- ]\d{1,4}(?:[- ]\d{2,4}){1,3}(?!\d)", re.ASCII)
_MY_NUMBER_RE = re.compile(r"(?<![\d-])\d{4}-\d{4}-\d{4}(?![\d-])", re.ASCII)
_IPV4_RE = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
    r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\d.])",
    re.ASCII,
)
# IPv6 (same shape as the TS IPV6_RE). Conservative, per the no-false-positives
# policy: only the full form (8 groups) or a "::"-compressed form with at least 2
# groups on the left. Does not match times ("12:34:56"), C++ ("std::vector"), or
# MAC addresses. Compressed forms with a single left group such as "fe80::1" are
# intentionally out of scope.
_IPV6_RE = re.compile(
    r"(?<![0-9A-Fa-f:])"
    r"(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){2,6}:(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,5})?)"
    r"(?![0-9A-Fa-f:])",
    re.ASCII,
)

_B = r"(?<![A-Za-z0-9_-])"
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("anthropic_api_key", re.compile(_B + r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_api_key", re.compile(_B + r"sk-(?!ant-)[A-Za-z0-9_-]{20,}")),
    ("aws_access_key", re.compile(_B + r"AKIA[0-9A-Z]{16}(?![A-Za-z0-9])")),
    ("github_token", re.compile(_B + r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("slack_token", re.compile(_B + r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(_B + r"AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])")),
    ("stripe_key", re.compile(_B + r"[sr]k_(?:live|test)_[A-Za-z0-9]{20,}")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("argosvix_api_key", re.compile(_B + r"argk_[a-z0-9]{20,}")),
]


@dataclass
class PolicyScanHit:
    kind: str  # "pii" | "secret"
    pattern: str
    path: str
    snippet: str


def luhn_valid(digits: str) -> bool:
    """Luhn checksum (validates that a card number is plausible)."""
    if not 13 <= len(digits) <= 19 or not digits.isdigit() or not digits.isascii():
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _mask(match: str) -> str:
    if len(match) <= 4:
        return "****"
    return f"{match[:2]}***{match[-2:]}"


def _is_binary_like(text: str) -> bool:
    if text.startswith("data:") and ";base64," in text:
        return True
    if len(text) >= BINARY_LIKE_MIN_CHARS and not re.search(r"\s", text):
        return True
    return False


def collect_text_values(payload: Any) -> list[tuple[str, str]]:
    """Recursively collect only string values from the payload as (path, text) pairs."""
    out: list[tuple[str, str]] = []
    seen: set[int] = set()

    def walk(value: Any, path: str, depth: int) -> None:
        if len(out) >= MAX_STRINGS:
            return
        if isinstance(value, str):
            if not value or _is_binary_like(value):
                return
            out.append((path, value[:MAX_STRING_SCAN_CHARS]))
            return
        if isinstance(value, (bytes, bytearray, memoryview)):
            return
        if depth >= MAX_DEPTH:
            return
        if isinstance(value, dict):
            if id(value) in seen:
                return
            seen.add(id(value))
            for k, v in value.items():
                walk(v, f"{path}.{k}" if path else str(k), depth + 1)
            return
        if isinstance(value, (list, tuple)):
            if id(value) in seen:
                return
            seen.add(id(value))
            for i, v in enumerate(value):
                walk(v, f"{path}[{i}]", depth + 1)
            return

    walk(payload, "", 0)
    return out


def _scan_text_for_pii(text: str) -> tuple[str, str] | None:
    m = _EMAIL_RE.search(text)
    if m:
        return ("email", m.group(0))
    for cand in _CC_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"[ -]", "", cand.group(0))
        if luhn_valid(digits):
            return ("credit_card", cand.group(0))
    m = _PHONE_JP_RE.search(text) or _PHONE_INTL_RE.search(text)
    if m:
        return ("phone", m.group(0))
    m = _MY_NUMBER_RE.search(text)
    if m:
        return ("my_number", m.group(0))
    m = _IPV4_RE.search(text)
    if m:
        return ("ipv4", m.group(0))
    m = _IPV6_RE.search(text)
    if m:
        return ("ipv6", m.group(0))
    return None


def _scan_text_for_secret(text: str) -> tuple[str, str] | None:
    for name, pattern in _SECRET_PATTERNS:
        m = pattern.search(text)
        if m:
            return (name, m.group(0))
    return None


def scan_policy_violation(
    payload: Any, *, pii: bool, secrets: bool
) -> PolicyScanHit | None:
    """Walk the payload and return the first violation. None when nothing is detected."""
    if not pii and not secrets:
        return None
    for path, text in collect_text_values(payload):
        if secrets:
            hit = _scan_text_for_secret(text)
            if hit:
                return PolicyScanHit("secret", hit[0], path, _mask(hit[1]))
        if pii:
            hit = _scan_text_for_pii(text)
            if hit:
                return PolicyScanHit("pii", hit[0], path, _mask(hit[1]))
    return None


def sanitize_model_for_message(model: str) -> str:
    """Sanitize a model name before including it in an error message (prevents raw text leakage)."""
    return re.sub(r"[^A-Za-z0-9._:/-]", "?", model)[:128]
