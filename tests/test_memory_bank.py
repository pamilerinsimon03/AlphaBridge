"""
Tests for the Memory Bank — deduplication, Casted algorithm,
content normalization, and atomic operations.
"""

import pytest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

from src.memory_bank import (
    generate_content_hash,
    generate_url_hash,
    ingest_opportunity,
    _normalize,
)


class TestNormalization:
    """Content normalization before hashing."""

    def test_strips_whitespace(self):
        assert _normalize("  hello  ") == "hello"

    def test_collapses_internal_whitespace(self):
        assert _normalize("hello   world\n\nfoo") == "hello world foo"

    def test_lowercases(self):
        assert _normalize("Hello WORLD") == "hello world"

    def test_identical_after_normalization(self):
        a = generate_content_hash("Hello  World ")
        b = generate_content_hash("hello world")
        assert a == b


class TestHashGeneration:
    def test_content_hash_deterministic(self):
        h1 = generate_content_hash("test content")
        h2 = generate_content_hash("test content")
        assert h1 == h2

    def test_url_hash_deterministic(self):
        h1 = generate_url_hash("https://example.com/path")
        h2 = generate_url_hash("https://example.com/path")
        assert h1 == h2

    def test_different_content_different_hash(self):
        h1 = generate_content_hash("content A")
        h2 = generate_content_hash("content B")
        assert h1 != h2


class TestIngestion:
    """Integration tests for the ingest_opportunity function."""

    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        """Set up a fresh in-memory-like test DB for each test."""
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db), \
             patch("src.memory_bank.get_connection") as mock_gc:
            from src.database import init_db, _get_raw_connection

            # Patch DB_PATH in database module too
            with patch("src.database.DB_PATH", test_db):
                init_db()

            self._test_db = test_db
            yield

    def _get_conn(self):
        import sqlite3
        conn = sqlite3.connect(str(self._test_db), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def test_new_opportunity_inserted_as_fresh(self):
        conn = self._get_conn()
        try:
            result = ingest_opportunity(
                "TestSource", "Some new opportunity content", "https://example.com/1", conn=conn
            )
            assert result["status"] == "inserted"
            assert result["new_status"] == "Fresh"
            assert result["mention_count"] == 1
        finally:
            conn.close()

    def test_duplicate_url_increments_mention(self):
        conn = self._get_conn()
        try:
            ingest_opportunity("Src", "Content A", "https://example.com/dup", conn=conn)
            result = ingest_opportunity("Src", "Content B different", "https://example.com/dup", conn=conn)
            assert result["status"] == "updated"
            assert result["mention_count"] == 2
        finally:
            conn.close()

    def test_duplicate_content_detected(self):
        conn = self._get_conn()
        try:
            ingest_opportunity("Src", "Same content here", "https://url1.com", conn=conn)
            result = ingest_opportunity("Src", "Same content here", "https://url2.com", conn=conn)
            assert result["status"] == "updated"
        finally:
            conn.close()

    def test_casted_after_mention_threshold(self):
        conn = self._get_conn()
        try:
            url = "https://example.com/popular"
            for i in range(6):
                result = ingest_opportunity("Src", f"Content variation {i}", url, conn=conn)

            # After 6 mentions (threshold is 5), should be Casted
            assert result["new_status"] == "Casted"
        finally:
            conn.close()
