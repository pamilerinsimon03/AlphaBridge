"""
Memory Bank — deduplication and the "Casted" decay algorithm.

Core responsibilities:
1. Hash incoming content for deduplication (dual-hash: URL + normalized content).
2. Insert new opportunities as 'Fresh'.
3. Increment Mention_Count for duplicates.
4. Automatically mark opportunities as 'Casted' when they exceed
   the mention or age thresholds (configurable in config.py).
"""

import hashlib
import re
from datetime import datetime, timezone

from src.config import CASTED_MENTION_THRESHOLD, CASTED_AGE_DAYS
from src.database import get_connection
from src.logger import get_logger

log = get_logger("memory_bank")


def _normalize(text: str) -> str:
    """
    Normalize content before hashing so cosmetic differences
    (extra whitespace, casing) don't create false duplicates.
    """
    text = text.strip().lower()
    text = re.sub(r"\s+", " ", text)
    return text


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_content_hash(raw_content: str) -> str:
    """Hash the normalized raw content."""
    return _sha256(_normalize(raw_content))


def generate_url_hash(url: str) -> str:
    """Hash the URL (stripped, lowercased)."""
    return _sha256(url.strip().lower())


def ingest_opportunity(
    source_name: str,
    raw_content: str,
    original_url: str | None = None,
    conn=None,
) -> dict:
    """
    Ingest an opportunity into the Memory Bank.

    Parameters
    ----------
    source_name : str
        The human-readable name of the data source.
    raw_content : str
        The raw scraped text.
    original_url : str, optional
        Direct link to the opportunity.
    conn : sqlite3.Connection, optional
        An existing connection for batch operations.  If *None*, a new
        connection is opened and closed automatically.

    Returns
    -------
    dict  with keys ``status`` ('inserted' | 'updated'), ``id``, ``new_status``,
          ``mention_count``.
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection().__enter__()

    try:
        return _do_ingest(conn, source_name, raw_content, original_url)
    finally:
        if owns_conn:
            conn.close()


def _do_ingest(conn, source_name: str, raw_content: str, original_url: str | None) -> dict:
    c = conn.cursor()
    now = datetime.now(timezone.utc)

    content_hash = generate_content_hash(raw_content)
    url_hash = generate_url_hash(original_url) if original_url else None

    # ── Check for duplicates (by content hash OR url hash) ──
    existing = None
    if url_hash:
        existing = c.execute(
            "SELECT * FROM opportunities WHERE URL_Hash = ? OR Content_Hash = ?",
            (url_hash, content_hash),
        ).fetchone()
    else:
        existing = c.execute(
            "SELECT * FROM opportunities WHERE Content_Hash = ?",
            (content_hash,),
        ).fetchone()

    if existing:
        return _handle_existing(c, conn, existing, now)
    else:
        return _handle_new(c, conn, source_name, raw_content, original_url,
                           content_hash, url_hash, now)


def _handle_existing(c, conn, existing, now: datetime) -> dict:
    """Increment mention count; maybe mark as Casted."""
    opp_id = existing["Opportunity_ID"]
    current_status = existing["Status"]

    # Atomic increment — no read-then-write race
    c.execute(
        "UPDATE opportunities SET Mention_Count = Mention_Count + 1, "
        "Last_Seen_Date = ? WHERE Opportunity_ID = ?",
        (now.isoformat(), opp_id),
    )

    new_mention_count = existing["Mention_Count"] + 1

    # Parse First_Seen_Date
    first_seen_str = existing["First_Seen_Date"]
    try:
        if first_seen_str.endswith("Z"):
            first_seen_str = first_seen_str.replace("Z", "+00:00")
        first_seen = datetime.fromisoformat(first_seen_str)
    except (ValueError, AttributeError):
        first_seen = now

    days_old = (now - first_seen).days

    # Only escalate to 'Casted' from 'Fresh' — never overwrite
    # 'Evaluated' or 'Delivered' status.
    new_status = current_status
    if current_status == "Fresh":
        if new_mention_count > CASTED_MENTION_THRESHOLD or days_old > CASTED_AGE_DAYS:
            new_status = "Casted"
            c.execute(
                "UPDATE opportunities SET Status = ? WHERE Opportunity_ID = ?",
                (new_status, opp_id),
            )
            log.info(
                "Opportunity #%d marked Casted (mentions=%d, age=%dd)",
                opp_id, new_mention_count, days_old,
            )

    conn.commit()
    return {
        "status": "updated",
        "id": opp_id,
        "new_status": new_status,
        "mention_count": new_mention_count,
    }


def _handle_new(c, conn, source_name, raw_content, original_url,
                content_hash, url_hash, now: datetime) -> dict:
    """Insert a brand-new opportunity."""
    c.execute(
        """
        INSERT INTO opportunities (
            Source_Name, Raw_Content, Original_URL, Content_Hash, URL_Hash,
            First_Seen_Date, Last_Seen_Date, Mention_Count, Status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'Fresh')
        """,
        (source_name, raw_content, original_url, content_hash, url_hash,
         now.isoformat(), now.isoformat()),
    )
    new_id = c.lastrowid
    conn.commit()
    log.debug("Ingested new opportunity #%d from %s", new_id, source_name)
    return {"status": "inserted", "id": new_id, "new_status": "Fresh", "mention_count": 1}
