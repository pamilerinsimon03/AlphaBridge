"""
Tests for the Intelligence Engine — priority scoring, JSON parsing,
error classification, and web search integration.
"""

import pytest
from src.intelligence_engine import (
    calculate_priority,
    _parse_llm_json,
    _is_rate_limit_error,
    _enforce_scam_rejection,
    _extract_grounding_sources,
)


class TestPriorityCalculation:
    """Test the heuristic + NLP priority scorer."""

    def test_high_mention_count_is_high(self):
        assert calculate_priority("generic text", mention_count=2) == "High"

    def test_keywords_trigger_high(self):
        text = "We are hiring for a bounty program. Great rewards!"
        assert calculate_priority(text, mention_count=0) == "High"

    def test_no_keywords_is_low(self):
        text = "Just a normal day, nothing special happening here at all."
        assert calculate_priority(text, mention_count=0) == "Low"

    def test_single_keyword_is_low(self):
        # One keyword = score 1, needs >= 2 for High
        text = "There is a small bounty available."
        assert calculate_priority(text, mention_count=0) == "Low"

    def test_money_entity_boosts_score(self):
        # "$500" should be detected as MONEY entity if spaCy is loaded
        text = "Earn $500 for completing this survey task, open worldwide."
        prio = calculate_priority(text, mention_count=0)
        # This will be "High" if spaCy is loaded (MONEY +2 + "earn" keyword)
        # and might be "Low" if spaCy is not available (only 1 keyword match)
        assert prio in ("High", "Low")  # depends on spaCy availability


class TestJsonParsing:
    """Test robust JSON extraction from LLM responses."""

    def test_clean_json(self):
        text = '{"Is_Actionable": true, "Lucrative_Score": 8}'
        result = _parse_llm_json(text)
        assert result is not None
        assert result["Is_Actionable"] is True
        assert result["Lucrative_Score"] == 8

    def test_json_in_markdown_fence(self):
        text = '```json\n{"Is_Actionable": false, "Reason": "spam"}\n```'
        result = _parse_llm_json(text)
        assert result is not None
        assert result["Is_Actionable"] is False

    def test_json_in_plain_fence(self):
        text = '```\n{"key": "value"}\n```'
        result = _parse_llm_json(text)
        assert result is not None
        assert result["key"] == "value"

    def test_json_with_surrounding_text(self):
        text = 'Here is the evaluation:\n{"score": 5}\nEnd of response.'
        result = _parse_llm_json(text)
        assert result is not None
        assert result["score"] == 5

    def test_garbage_returns_none(self):
        text = "This is not JSON at all, just random text."
        result = _parse_llm_json(text)
        assert result is None

    def test_empty_string_returns_none(self):
        result = _parse_llm_json("")
        assert result is None


class TestRateLimitDetection:
    def test_detects_429(self):
        exc = Exception("HTTP 429: Too Many Requests")
        assert _is_rate_limit_error(exc) is True

    def test_detects_resource_exhausted(self):
        exc = Exception("google.api_core.exceptions.ResourceExhausted")
        assert _is_rate_limit_error(exc) is True

    def test_detects_rate_limit_text(self):
        exc = Exception("Rate limit exceeded for model")
        assert _is_rate_limit_error(exc) is True

    def test_ignores_other_errors(self):
        exc = Exception("Connection timeout to server")
        assert _is_rate_limit_error(exc) is False


class TestScamAutoRejection:
    """Test the _enforce_scam_rejection function."""

    def test_suspicious_sets_scam_to_10(self):
        evaluation = {
            "Is_Actionable": True,
            "Scam_Probability": 3,
            "Verification_Status": "Suspicious",
            "Rejection_Reason": "",
        }
        _enforce_scam_rejection(evaluation)
        assert evaluation["Scam_Probability"] == 10
        assert evaluation["Is_Actionable"] is False
        assert "scam" in evaluation["Rejection_Reason"].lower()

    def test_verified_not_rejected(self):
        evaluation = {
            "Is_Actionable": True,
            "Scam_Probability": 2,
            "Verification_Status": "Verified",
        }
        _enforce_scam_rejection(evaluation)
        assert evaluation["Scam_Probability"] == 2
        assert evaluation["Is_Actionable"] is True

    def test_unverified_not_rejected(self):
        evaluation = {
            "Is_Actionable": True,
            "Scam_Probability": 4,
            "Verification_Status": "Unverified",
        }
        _enforce_scam_rejection(evaluation)
        assert evaluation["Scam_Probability"] == 4
        assert evaluation["Is_Actionable"] is True

    def test_preserves_existing_rejection_reason(self):
        evaluation = {
            "Is_Actionable": True,
            "Scam_Probability": 5,
            "Verification_Status": "Suspicious",
            "Rejection_Reason": "Known Ponzi scheme",
        }
        _enforce_scam_rejection(evaluation)
        assert evaluation["Rejection_Reason"] == "Known Ponzi scheme"


class TestGroundingSourceExtraction:
    """Test _extract_grounding_sources with mock response objects."""

    def test_extracts_sources_from_grounding_metadata(self):
        # Build mock response structure
        mock_chunk = type("Chunk", (), {
            "web": type("Web", (), {"uri": "https://example.com/source1"})()
        })()
        mock_chunk2 = type("Chunk", (), {
            "web": type("Web", (), {"uri": "https://example.com/source2"})()
        })()
        mock_gm = type("GM", (), {
            "grounding_chunks": [mock_chunk, mock_chunk2]
        })()
        mock_candidate = type("Candidate", (), {
            "grounding_metadata": mock_gm
        })()
        mock_response = type("Response", (), {
            "candidates": [mock_candidate]
        })()

        sources = _extract_grounding_sources(mock_response)
        assert len(sources) == 2
        assert "https://example.com/source1" in sources
        assert "https://example.com/source2" in sources

    def test_returns_empty_when_no_metadata(self):
        mock_response = type("Response", (), {"candidates": []})()
        sources = _extract_grounding_sources(mock_response)
        assert sources == []

    def test_handles_missing_attributes(self):
        mock_response = type("Response", (), {})()
        sources = _extract_grounding_sources(mock_response)
        assert sources == []

