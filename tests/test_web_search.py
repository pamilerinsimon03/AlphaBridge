"""
Tests for the Web Search module — DDG search, discovery, research,
and graceful degradation.
"""

from unittest.mock import patch, MagicMock
import pytest
from src.web_search import (
    search_ddg,
    format_search_context,
    discover_opportunities,
    research_opportunity,
    _extract_key_entity,
)


# ── Mock DDG results ──────────────────────────────────────────────────

MOCK_DDG_RESULTS = [
    {
        "title": "Earn $50/hr Beta Testing New AI Platform",
        "href": "https://example.com/beta-test",
        "body": "A new AI startup is looking for beta testers worldwide. No experience needed.",
    },
    {
        "title": "Remote Data Annotation Job - Open Globally",
        "href": "https://example.com/data-annotation",
        "body": "Data annotation tasks paying $15/hour. Available in Nigeria and 50+ countries.",
    },
    {
        "title": "New Crypto Airdrop - Testnet Launch",
        "href": "https://example.com/crypto-airdrop",
        "body": "Early testnet participants can earn tokens worth up to $200.",
    },
]


# ═══════════════════════════════════════════════════════════════════════
# format_search_context
# ═══════════════════════════════════════════════════════════════════════

class TestFormatSearchContext:
    def test_formats_results_correctly(self):
        context = format_search_context(MOCK_DDG_RESULTS)
        assert "Web Research Results:" in context
        assert "Earn $50/hr Beta Testing" in context
        assert "https://example.com/beta-test" in context

    def test_empty_results_returns_empty(self):
        assert format_search_context([]) == ""

    def test_deduplicates_by_url(self):
        duped = MOCK_DDG_RESULTS + [MOCK_DDG_RESULTS[0]]
        context = format_search_context(duped)
        # Should only appear once
        assert context.count("https://example.com/beta-test") == 1

    def test_handles_missing_fields(self):
        results = [{"title": "Test", "href": "", "body": ""}]
        context = format_search_context(results)
        # Should still produce output (empty URL is still added)
        assert "Test" in context


# ═══════════════════════════════════════════════════════════════════════
# search_ddg
# ═══════════════════════════════════════════════════════════════════════

class TestSearchDDG:
    @patch("src.web_search._get_ddgs")
    def test_returns_results_on_success(self, mock_get_ddgs):
        mock_client = MagicMock()
        mock_client.text.return_value = MOCK_DDG_RESULTS
        mock_get_ddgs.return_value = mock_client

        results = search_ddg("test query", max_results=3)
        assert len(results) == 3
        assert results[0]["title"] == "Earn $50/hr Beta Testing New AI Platform"

    @patch("src.web_search._get_ddgs")
    def test_returns_empty_on_rate_limit(self, mock_get_ddgs):
        mock_client = MagicMock()
        mock_client.text.side_effect = Exception("RatelimitException: too many requests")
        mock_get_ddgs.return_value = mock_client

        results = search_ddg("test query")
        assert results == []

    @patch("src.web_search._get_ddgs")
    def test_returns_empty_when_ddgs_unavailable(self, mock_get_ddgs):
        mock_get_ddgs.return_value = None
        results = search_ddg("test query")
        assert results == []

    @patch("src.web_search.WEB_SEARCH_ENABLED", False)
    def test_returns_empty_when_disabled(self):
        results = search_ddg("test query")
        assert results == []


# ═══════════════════════════════════════════════════════════════════════
# discover_opportunities
# ═══════════════════════════════════════════════════════════════════════

class TestDiscoverOpportunities:
    @patch("src.web_search.search_ddg")
    @patch("src.web_search.time")
    def test_discovery_returns_normalised_results(self, mock_time, mock_search):
        mock_search.return_value = MOCK_DDG_RESULTS

        queries = [
            {"q": "beta testing remote 2026", "region": "wt-wt"},
        ]
        results = discover_opportunities(queries, max_results=5, rotate=1)

        assert len(results) == 3
        assert results[0]["source_name"] == "Web Discovery"
        assert "Title:" in results[0]["raw_content"]
        assert results[0]["original_url"] == "https://example.com/beta-test"

    @patch("src.web_search.search_ddg")
    @patch("src.web_search.time")
    def test_rotation_limits_queries(self, mock_time, mock_search):
        mock_search.return_value = MOCK_DDG_RESULTS[:1]

        queries = [
            {"q": "query 1"},
            {"q": "query 2"},
            {"q": "query 3"},
            {"q": "query 4"},
            {"q": "query 5"},
        ]
        # Only 2 should be selected via rotation
        results = discover_opportunities(queries, rotate=2)

        assert mock_search.call_count == 2

    def test_empty_queries_returns_empty(self):
        results = discover_opportunities([], rotate=3)
        assert results == []

    @patch("src.web_search.WEB_SEARCH_ENABLED", False)
    def test_disabled_returns_empty(self):
        results = discover_opportunities([{"q": "test"}], rotate=1)
        assert results == []


# ═══════════════════════════════════════════════════════════════════════
# _extract_key_entity
# ═══════════════════════════════════════════════════════════════════════

class TestExtractKeyEntity:
    def test_extracts_from_title(self):
        content = "Title: Earn $500 with CoolPlatform Beta Test\n\nContent: Sign up now."
        entity = _extract_key_entity(content)
        assert entity is not None
        assert "CoolPlatform" in entity

    def test_extracts_from_content_when_no_title(self):
        content = "This is a really interesting opportunity to earn money online."
        entity = _extract_key_entity(content)
        assert entity is not None
        assert len(entity) >= 5

    def test_returns_none_for_very_short_content(self):
        entity = _extract_key_entity("Hi")
        assert entity is None

    def test_truncates_long_titles(self):
        long_title = "Title: " + "A" * 100
        entity = _extract_key_entity(long_title)
        assert entity is not None
        assert len(entity) <= 60


# ═══════════════════════════════════════════════════════════════════════
# research_opportunity
# ═══════════════════════════════════════════════════════════════════════

class TestResearchOpportunity:
    @patch("src.web_search.search_ddg")
    @patch("src.web_search.time")
    def test_builds_research_context(self, mock_time, mock_search):
        mock_search.return_value = MOCK_DDG_RESULTS[:1]

        content = "Title: CoolPlatform Beta Testing Opportunity\n\nContent: Earn money testing."
        context = research_opportunity(content)

        assert context != ""
        assert "Web Research Results:" in context
        # Should have called search_ddg for each research template
        assert mock_search.call_count == 3  # 3 research templates

    @patch("src.web_search.search_ddg")
    @patch("src.web_search.time")
    def test_returns_empty_on_no_results(self, mock_time, mock_search):
        mock_search.return_value = []

        content = "Title: Unknown Platform\n\nContent: Details here."
        context = research_opportunity(content)
        assert context == ""

    @patch("src.web_search.WEB_SEARCH_ENABLED", False)
    def test_disabled_returns_empty(self):
        context = research_opportunity("Title: Test\n\nContent: test content here.")
        assert context == ""
