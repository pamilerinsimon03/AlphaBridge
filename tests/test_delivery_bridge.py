"""
Tests for the Delivery Bridge — digest formatting, Markdown escaping,
and message chunking.
"""

import pytest
from unittest.mock import MagicMock
from src.delivery_bridge import (
    _escape_mdv2,
    format_digest,
    _chunk_message,
)


class TestMarkdownV2Escaping:
    """Verify comprehensive MarkdownV2 escaping."""

    def test_escapes_underscores(self):
        assert _escape_mdv2("hello_world") == "hello\\_world"

    def test_escapes_asterisks(self):
        assert _escape_mdv2("*bold*") == "\\*bold\\*"

    def test_escapes_brackets(self):
        assert _escape_mdv2("[link](url)") == "\\[link\\]\\(url\\)"

    def test_escapes_dots(self):
        assert _escape_mdv2("v2.0") == "v2\\.0"

    def test_escapes_exclamation(self):
        assert _escape_mdv2("Wow!") == "Wow\\!"

    def test_escapes_hash(self):
        assert _escape_mdv2("#channel") == "\\#channel"

    def test_plain_text_unchanged(self):
        assert _escape_mdv2("hello world") == "hello world"

    def test_empty_string(self):
        assert _escape_mdv2("") == ""


class TestDigestFormatting:
    """Verify digest output structure."""

    def _make_opp(self, **overrides):
        base = {
            "Opportunity_Type": "Beta Test",
            "Executive_Summary": "Test a new app for $20/hr.",
            "Expected_Payout": "$20/hr",
            "Original_URL": "https://example.com/opp",
            "Lucrative_Score": 8,
        }
        base.update(overrides)
        return MagicMock(**{"__getitem__": lambda s, k: base[k]})

    def test_empty_opportunities(self):
        result = format_digest([])
        assert "No un\\-casted alpha" in result or "No un-casted alpha" in result

    def test_single_opportunity(self):
        opps = [self._make_opp()]
        result = format_digest(opps)
        assert "AlphaBridge Digest" in result
        assert "Beta Test" in result
        assert "example.com" in result

    def test_multiple_opportunities(self):
        opps = [
            self._make_opp(Opportunity_Type="Type A", Lucrative_Score=9),
            self._make_opp(Opportunity_Type="Type B", Lucrative_Score=7),
        ]
        result = format_digest(opps)
        assert "Type A" in result
        assert "Type B" in result

    def test_special_chars_escaped(self):
        opps = [self._make_opp(Executive_Summary="Earn $50.00! (seriously)")]
        result = format_digest(opps)
        # Dots, parens, and exclamation are MarkdownV2 specials and must be escaped
        assert "\\." in result
        assert "\\!" in result
        assert "\\(" in result


class TestMessageChunking:
    """Verify chunking respects Telegram's message limit."""

    def test_short_message_no_chunking(self):
        msg = "Short message"
        chunks = _chunk_message(msg, max_len=4096)
        assert len(chunks) == 1
        assert chunks[0] == msg

    def test_long_message_is_chunked(self):
        msg = "Line\n" * 2000  # way over 4096
        chunks = _chunk_message(msg, max_len=100)
        assert len(chunks) > 1
        for chunk in chunks:
            assert len(chunk) <= 100

    def test_chunking_splits_on_newline(self):
        msg = "AAAA\nBBBB\nCCCC\nDDDD"
        chunks = _chunk_message(msg, max_len=10)
        # Should split on newlines, not mid-word
        for chunk in chunks:
            assert "\n" not in chunk or len(chunk) <= 10

    def test_empty_message(self):
        chunks = _chunk_message("", max_len=4096)
        assert chunks == [""]
