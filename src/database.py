"""
Database layer for AlphaBridge.

Provides:
- WAL-mode SQLite with busy-timeout and proper indexes
- Context-manager connection (``with get_connection() as conn:``)
- Auto-migration so patch_db.py is no longer needed
"""

import sqlite3
from contextlib import contextmanager

from src.config import DB_PATH
from src.logger import get_logger

log = get_logger("database")

# ── Schema version history ─────────────────────────────────────────────
# Add new migrations to the end of this list.  Each entry is a list of
# SQL statements that move the schema from version N-1 → N.
_MIGRATIONS: list[list[str]] = [
    # v1 — initial schema
    [
        """
        CREATE TABLE IF NOT EXISTS opportunities (
            Opportunity_ID    INTEGER PRIMARY KEY AUTOINCREMENT,
            Source_Name       TEXT    NOT NULL,
            Raw_Content       TEXT    NOT NULL,
            Original_URL      TEXT,
            Content_Hash      TEXT    UNIQUE NOT NULL,
            URL_Hash          TEXT,
            First_Seen_Date   TEXT    NOT NULL,
            Last_Seen_Date    TEXT,
            Mention_Count     INTEGER DEFAULT 1,
            Status            TEXT    DEFAULT 'Fresh',
            Is_Actionable     BOOLEAN DEFAULT 0,
            Rejection_Reason  TEXT,
            Opportunity_Type  TEXT,
            Expected_Payout   TEXT,
            Category          TEXT,
            Geo_Viability     BOOLEAN,
            Scam_Probability  INTEGER,
            Lucrative_Score   INTEGER,
            Executive_Summary TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_status       ON opportunities (Status)",
        "CREATE INDEX IF NOT EXISTS idx_content_hash ON opportunities (Content_Hash)",
        "CREATE INDEX IF NOT EXISTS idx_url_hash     ON opportunities (URL_Hash)",
        "CREATE INDEX IF NOT EXISTS idx_lucrative    ON opportunities (Lucrative_Score DESC)",
        "CREATE INDEX IF NOT EXISTS idx_first_seen   ON opportunities (First_Seen_Date)",
    ],
    # v2 — Web search enrichment columns
    [
        "ALTER TABLE opportunities ADD COLUMN Web_Sources TEXT",
        "ALTER TABLE opportunities ADD COLUMN Verification_Status TEXT DEFAULT 'Unverified'",
    ],
    # v3 - lifecycle timestamps for backlog evaluation and delivery windows
    [
        "ALTER TABLE opportunities ADD COLUMN Evaluated_Date TEXT",
        "ALTER TABLE opportunities ADD COLUMN Delivered_Date TEXT",
        "CREATE INDEX IF NOT EXISTS idx_evaluated_date ON opportunities (Evaluated_Date)",
    ],
]


def _get_raw_connection() -> sqlite3.Connection:
    """Open a raw SQLite connection with recommended PRAGMAs."""
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_connection():
    """
    Context-managed database connection.

    Usage::

        with get_connection() as conn:
            conn.execute("SELECT ...")
            conn.commit()

    The connection is always closed when the block exits, even on error.
    """
    conn = _get_raw_connection()
    try:
        yield conn
    finally:
        conn.close()


def _current_version(conn: sqlite3.Connection) -> int:
    """Return the current schema version (0 if brand-new DB)."""
    try:
        row = conn.execute("SELECT version FROM _schema_version").fetchone()
        return row["version"] if row else 0
    except sqlite3.OperationalError:
        return 0


def _set_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS _schema_version (version INTEGER NOT NULL)"
    )
    conn.execute("DELETE FROM _schema_version")
    conn.execute("INSERT INTO _schema_version (version) VALUES (?)", (version,))


def init_db() -> None:
    """Ensure the database exists and all migrations are applied."""
    with get_connection() as conn:
        current = _current_version(conn)
        target = len(_MIGRATIONS)

        if current >= target:
            log.debug("Database schema is up-to-date (v%d).", current)
            return

        log.info(
            "Migrating database from v%d → v%d ...", current, target
        )

        # Handle pre-existing databases from before the migration system existed
        if current == 0:
            row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='opportunities'").fetchone()
            if row:
                for col_name, col_type in [("URL_Hash", "TEXT"), ("Last_Seen_Date", "TEXT")]:
                    try:
                        conn.execute(f"ALTER TABLE opportunities ADD COLUMN {col_name} {col_type}")
                    except sqlite3.OperationalError:
                        pass

        for version_idx in range(current, target):
            for stmt in _MIGRATIONS[version_idx]:
                conn.execute(stmt)
            log.debug("Applied migration v%d.", version_idx + 1)

        _set_version(conn, target)
        conn.commit()
        log.info("Database migration complete (now v%d).", target)


if __name__ == "__main__":
    init_db()
    print("Database initialized.")
