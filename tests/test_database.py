"""
Tests for the database module — schema creation, migrations, and
connection context manager.
"""

import sqlite3
import pytest
from unittest.mock import patch

from src.config import DB_PATH


class TestDatabaseInit:
    """Verify schema creation and migration logic."""

    def test_init_db_creates_tables(self, tmp_path):
        """init_db should create the opportunities table and _schema_version."""
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db):
            from src.database import init_db, get_connection

            init_db()

            with get_connection() as conn:
                # Check opportunities table exists
                tables = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                table_names = {row["name"] for row in tables}
                assert "opportunities" in table_names
                assert "_schema_version" in table_names

    def test_init_db_is_idempotent(self, tmp_path):
        """Running init_db twice should not error or duplicate data."""
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db):
            from src.database import init_db

            init_db()
            init_db()  # should not raise

    def test_indexes_are_created(self, tmp_path):
        """Verify performance-critical indexes exist."""
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db):
            from src.database import init_db, get_connection

            init_db()

            with get_connection() as conn:
                indexes = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
                index_names = {row["name"] for row in indexes}
                assert "idx_status" in index_names
                assert "idx_content_hash" in index_names
                assert "idx_lucrative" in index_names


class TestConnectionContextManager:
    """Verify the context manager properly opens and closes connections."""

    def test_connection_closes_on_exit(self, tmp_path):
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db):
            from src.database import get_connection

            with get_connection() as conn:
                conn.execute("SELECT 1")
                # Should not raise inside the block

            # After exiting, the connection should be closed
            # Attempting to use it should raise
            with pytest.raises(Exception):
                conn.execute("SELECT 1")

    def test_wal_mode_enabled(self, tmp_path):
        test_db = tmp_path / "test.db"
        with patch("src.database.DB_PATH", test_db):
            from src.database import get_connection

            with get_connection() as conn:
                result = conn.execute("PRAGMA journal_mode").fetchone()
                assert result[0] == "wal"
