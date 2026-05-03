"""
Delivery Bridge — formats and sends curated opportunity digests via Telegram.

Improvements over original:
- MarkdownV2 with comprehensive escaping (no more broken messages)
- Message chunking for digests exceeding Telegram's 4096-char limit
- Time-based filtering (only deliver opportunities from the last N days)
- Per-item delivery status (not all-or-nothing)
- Retry logic on Telegram API calls
- Configurable delivery cadence (daily/weekly)
"""

import time
from datetime import datetime, timezone

import requests

from src.config import (
    DELIVERY_LOOKBACK_DAYS,
    DELIVERY_MAX_ITEMS,
    DELIVERY_MAX_SCAM_PROBABILITY,
    DELIVERY_MIN_LUCRATIVE_SCORE,
    DELIVERY_PROMISING_MAX_SCAM_PROBABILITY,
    DELIVERY_PROMISING_MIN_LUCRATIVE_SCORE,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_MAX_MESSAGE_LENGTH,
)
from src.database import get_connection
from src.logger import get_logger

log = get_logger("delivery")

# ── Telegram MarkdownV2 escaping ───────────────────────────────────────

_MARKDOWNV2_ESCAPE_CHARS = r"_*[]()~`>#+-=|{}.!"


def _escape_mdv2(text: str) -> str:
    """Escape all MarkdownV2 special characters in plain text."""
    result = []
    for ch in str(text):
        if ch in _MARKDOWNV2_ESCAPE_CHARS:
            result.append("\\")
        result.append(ch)
    return "".join(result)


# ── Digest formatting ─────────────────────────────────────────────────

def format_digest(opportunities: list) -> str:
    """
    Build a MarkdownV2-safe digest string from a list of opportunity rows.
    """
    if not opportunities:
        return _escape_mdv2("No un-casted alpha found. Keeping the signal clean. 🔇")

    lines = [
        "🚀 *AlphaBridge Digest* 🚀\n",
        _escape_mdv2("Here are the top vetted opportunities:") + "\n",
    ]

    for idx, opp in enumerate(opportunities, 1):
        opp_type = _escape_mdv2(opp["Opportunity_Type"] or "Unknown")
        summary = _escape_mdv2(opp["Executive_Summary"] or "No summary available.")
        payout = _escape_mdv2(opp["Expected_Payout"] or "Unknown")
        score = _escape_mdv2(str(opp["Lucrative_Score"]))
        url = opp["Original_URL"] or ""

        # Verification badge
        verification = opp["Verification_Status"] if "Verification_Status" in opp.keys() else "Unverified"
        if verification == "Verified":
            badge = "✅ Verified"
        elif verification == "Suspicious":
            badge = "🚫 Suspicious"
        else:
            badge = "⚠️ Unverified"

        lines.append(f"*{_escape_mdv2(str(idx))}\\. \\[{opp_type}\\]*")
        lines.append(f"💡 {summary}")
        lines.append(f"💰 Expected Payout: {payout}")

        if url:
            # URLs inside MarkdownV2 links don't need escaping
            link_text = _escape_mdv2("Open Link")
            lines.append(f"🔗 [{link_text}]({url})")

        lines.append(f"📊 Lucrative Score: {score}/10")
        lines.append(f"🛡️ {_escape_mdv2(badge)}")

        # Web sources footnote (if available)
        web_sources_raw = opp["Web_Sources"] if "Web_Sources" in opp.keys() else None
        if web_sources_raw:
            try:
                import json
                sources_list = json.loads(web_sources_raw) if isinstance(web_sources_raw, str) else web_sources_raw
                if isinstance(sources_list, list) and sources_list:
                    source_links = []
                    for i, src_url in enumerate(sources_list[:3], 1):
                        src_text = _escape_mdv2(f"Source {i}")
                        source_links.append(f"[{src_text}]({src_url})")
                    lines.append(f"📎 {' \\| '.join(source_links)}")
            except (json.JSONDecodeError, TypeError):
                pass

        lines.append("─" * 20)

    return "\n".join(lines)


# ── Message chunking ──────────────────────────────────────────────────

def _chunk_message(text: str, max_len: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> list[str]:
    """
    Split a long message into chunks that fit within Telegram's limit.
    Tries to split on newlines to avoid breaking formatting.
    """
    if len(text) <= max_len:
        return [text]

    chunks = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break

        # Find the last newline within the limit
        split_at = text.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = max_len  # hard split as last resort

        chunks.append(text[:split_at])
        text = text[split_at:].lstrip("\n")

    return chunks


# ── Telegram sending ──────────────────────────────────────────────────

def _is_telegram_configured() -> bool:
    if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == "your_telegram_bot_token_here":
        return False
    if not TELEGRAM_CHAT_ID or TELEGRAM_CHAT_ID == "your_telegram_chat_id_here":
        return False
    return True


def send_telegram_message(text: str) -> bool:
    """
    Send a MarkdownV2 message to the configured Telegram chat.
    Falls back to mock mode if credentials are missing.
    Returns True on success.
    """
    if not _is_telegram_configured():
        log.info("Telegram not configured — using mock delivery.")
        print("\n┌─── MOCK TELEGRAM SEND ───┐")
        print(text)
        print("└──────────────────────────┘\n")
        return True

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"

    chunks = _chunk_message(text)
    all_ok = True

    for i, chunk in enumerate(chunks):
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "MarkdownV2",
            "disable_web_page_preview": True,
        }

        success = False
        for attempt in range(3):
            try:
                resp = requests.post(url, json=payload, timeout=15)
                if resp.status_code == 200:
                    success = True
                    break
                elif resp.status_code == 429:
                    retry_after = resp.json().get("parameters", {}).get("retry_after", 5)
                    log.warning("Telegram rate limited — waiting %ds", retry_after)
                    time.sleep(retry_after)
                else:
                    log.error(
                        "Telegram API error %d: %s", resp.status_code, resp.text
                    )
                    # If MarkdownV2 parsing failed, retry as plain text
                    if resp.status_code == 400 and "parse" in resp.text.lower():
                        log.warning("Retrying chunk %d as plain text…", i + 1)
                        payload["parse_mode"] = ""
                        # Strip out the escape characters so the plain text is readable
                        payload["text"] = payload["text"].replace("\\", "")
                        continue
                    break
            except requests.RequestException as exc:
                wait = 2 * (attempt + 1)
                log.warning(
                    "Telegram send failed (attempt %d/3): %s — retrying in %ds",
                    attempt + 1, exc, wait,
                )
                time.sleep(wait)

        if not success:
            log.error("Failed to send chunk %d/%d.", i + 1, len(chunks))
            all_ok = False

        # Small delay between chunks to avoid rate limits
        if i < len(chunks) - 1:
            time.sleep(1)

    return all_ok


# ── Main delivery logic ──────────────────────────────────────────────

def deliver_opportunities() -> None:
    """
    Query for deliverable opportunities, format a digest,
    send via Telegram, and mark each as 'Delivered'.
    """
    with get_connection() as conn:
        c = conn.cursor()

        c.execute(
            """
            SELECT * FROM opportunities
            WHERE Status = 'Evaluated'
              AND Geo_Viability = 1
              AND Is_Actionable = 1
              AND Verification_Status != 'Suspicious'
              AND (
                    (Scam_Probability <= ? AND Lucrative_Score >= ?)
                 OR (Scam_Probability <= ? AND Lucrative_Score >= ?)
              )
              AND COALESCE(Evaluated_Date, First_Seen_Date) >= datetime('now', ?)
            ORDER BY Lucrative_Score DESC
            LIMIT ?
            """,
            (
                DELIVERY_MAX_SCAM_PROBABILITY,
                DELIVERY_MIN_LUCRATIVE_SCORE,
                DELIVERY_PROMISING_MAX_SCAM_PROBABILITY,
                DELIVERY_PROMISING_MIN_LUCRATIVE_SCORE,
                f"-{DELIVERY_LOOKBACK_DAYS} days",
                DELIVERY_MAX_ITEMS,
            ),
        )
        opportunities = c.fetchall()

        if not opportunities:
            log.info("No viable opportunities to deliver.")
            return

        log.info("Found %d opportunities for delivery.", len(opportunities))
        digest = format_digest(opportunities)
        success = send_telegram_message(digest)

        if success:
            # Mark each as Delivered individually
            delivered_count = 0
            for opp in opportunities:
                try:
                    c.execute(
                        "UPDATE opportunities SET Status = 'Delivered', Delivered_Date = ? "
                        "WHERE Opportunity_ID = ?",
                        (datetime.now(timezone.utc).isoformat(), opp["Opportunity_ID"]),
                    )
                    delivered_count += 1
                except Exception as exc:
                    log.error(
                        "Failed to mark #%d as Delivered: %s",
                        opp["Opportunity_ID"], exc,
                    )
            conn.commit()
            log.info("Delivered and marked %d opportunities.", delivered_count)
        else:
            log.error(
                "Delivery failed — %d opportunities remain as 'Evaluated'.",
                len(opportunities),
            )


if __name__ == "__main__":
    deliver_opportunities()
