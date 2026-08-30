"""Pre-send 64KB body truncation (_truncate_body_for_ingest + _capture_bodies integration).

The backend ingest rejects records outright when promptBody / completionBody
exceed MAX_PLAINTEXT_BODY_BYTES = 64 * 1024. The check uses JS `.length`, which is
UTF-16 code units (neither Python len()'s code points nor UTF-8 bytes). The SDK
truncates to within the limit including the marker before sending.
"""

from __future__ import annotations

from argosvix.client import (
    _BODY_TRUNCATED_MARKER,
    _INGEST_MAX_BODY_UNITS,
    _capture_bodies,
    _truncate_body_for_ingest,
)

LIMIT = _INGEST_MAX_BODY_UNITS  # 65536
MARKER = _BODY_TRUNCATED_MARKER  # "…[truncated]" = 12 units (all BMP)


def _utf16_units(text: str) -> int:
    """UTF-16 code unit count, the same unit as the backend's check (JS string.length)."""
    return len(text.encode("utf-16-le")) // 2


class TestTruncateBoundaries:
    def test_exactly_at_limit_unchanged(self) -> None:
        body = "a" * LIMIT
        assert _truncate_body_for_ingest(body) is body

    def test_limit_plus_one_truncated_to_limit(self) -> None:
        out = _truncate_body_for_ingest("a" * (LIMIT + 1))
        assert _utf16_units(out) == LIMIT
        assert out.endswith(MARKER)
        assert out.startswith("aaa")

    def test_unit_is_utf16_not_utf8_bytes(self) -> None:
        # "あ" is 3 bytes in UTF-8 (equivalent to ~192KB total) but 1 UTF-16 code unit.
        body = "あ" * LIMIT
        assert _truncate_body_for_ingest(body) is body

    def test_unit_is_utf16_not_codepoints(self) -> None:
        # An emoji is 1 code point for Python len() but 2 UTF-16 units.
        # 32769 of them = 65538 units > the limit, so it gets truncated
        # (a len()-based check would let it through).
        out = _truncate_body_for_ingest("😀" * (LIMIT // 2 + 1))
        assert _utf16_units(out) <= LIMIT
        assert out.endswith(MARKER)

    def test_emoji_exactly_at_limit_unchanged(self) -> None:
        body = "😀" * (LIMIT // 2)  # exactly 65536 units
        assert _truncate_body_for_ingest(body) is body

    def test_lone_surrogate_does_not_raise(self) -> None:
        # Python str may legally hold lone surrogates (e.g. from lossy upstream
        # decoding). A strict utf-16 encode would raise UnicodeEncodeError and
        # turn the capture into a lost record (publish-gate review finding).
        short = "abc" + "\ud800" + "def"
        assert _truncate_body_for_ingest(short) == short
        long = ("x" * (LIMIT + 100)) + "\ud800"
        out = _truncate_body_for_ingest(long)
        assert _utf16_units(out) <= LIMIT
        assert out.endswith(MARKER)

    def test_cut_point_does_not_split_surrogate_pair(self) -> None:
        # A setup where the cut point (LIMIT - 12 = 65524 units) falls mid-emoji-pair.
        cut_point = LIMIT - len(MARKER)  # 65524
        body = "a" * (cut_point - 1) + "😀" * 16
        out = _truncate_body_for_ingest(body)
        assert _utf16_units(out) <= LIMIT
        assert out.endswith(MARKER)
        kept = out[: -len(MARKER)]
        # No lone high surrogate remains (only the 'a's are kept).
        assert kept == "a" * (cut_point - 1)
        # If a lone surrogate remained, UTF-8 encoding would fail = unsendable as JSON.
        out.encode("utf-8")


class TestCaptureBodiesIntegration:
    def test_oversized_bodies_truncated(self) -> None:
        out = _capture_bodies("p" * (LIMIT + 5000), "c" * (LIMIT + 5000))
        assert _utf16_units(out["prompt_body"]) <= LIMIT
        assert out["prompt_body"].endswith(MARKER)
        assert _utf16_units(out["completion_body"]) <= LIMIT
        assert out["completion_body"].endswith(MARKER)

    def test_small_bodies_unchanged(self) -> None:
        out = _capture_bodies("hello prompt", "hello completion")
        assert out["prompt_body"] == "hello prompt"
        assert out["completion_body"] == "hello completion"

    def test_truncation_applies_after_redaction(self) -> None:
        # "a@b.co" (6 units) -> "[REDACTED_EMAIL]" (16 units): the limit is exceeded
        # only after redaction (raw = 65,200 units <= limit; after redaction =
        # 66,200 units > limit).
        emails = " ".join(["a@b.co"] * 100)
        body = "x" * 64_500 + " " + emails
        assert _utf16_units(body) <= LIMIT
        out = _capture_bodies(body, None)
        assert _utf16_units(out["prompt_body"]) <= LIMIT
        assert out["prompt_body"].endswith(MARKER)
