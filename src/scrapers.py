"""
Ingestion Engine — modular scrapers for all supported source types.

Architecture
------------
Each source type has its own scraper function.
The ``run_scrapers()`` orchestrator:

1. Loads sources.json
2. Sorts by priority (high → medium → low)
3. Groups by type and dispatches to the appropriate scraper
4. Uses a single Playwright browser instance for ALL html_scrape sources
5. Each scraper manages its own DB connection (thread-safe)
6. Reddit/HN scraped sequentially with rate-limit delays to avoid 403s
"""

import asyncio
import json
import time

import requests
from bs4 import BeautifulSoup

from src.config import (
    DEFAULT_HEADERS,
    DISCORD_USER_TOKEN,
    SCRAPER_BASE_BACKOFF,
    SCRAPER_DEFAULT_RATE_LIMIT,
    SCRAPER_DEFAULT_TIMEOUT,
    SCRAPER_MAX_ITEMS_PER_SOURCE,
    SCRAPER_MAX_RETRIES,
    SCRAPER_MIN_CONTENT_LENGTH,
    SCRAPER_PLAYWRIGHT_TIMEOUT,
    SOURCES_FILE,
    TELEGRAM_API_HASH,
    TELEGRAM_API_ID,
    BASE_DIR,
    WEB_SEARCH_ENABLED,
)
from src.database import get_connection
from src.logger import get_logger
from src.memory_bank import ingest_opportunity

log = get_logger("scrapers")

# ── Shared HTTP session ────────────────────────────────────────────────
_session: requests.Session | None = None


def _get_session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(DEFAULT_HEADERS)
    return _session


# ── HTTP status codes that should NOT be retried ───────────────────────
_NON_RETRYABLE_STATUS = frozenset({400, 401, 403, 404, 405, 410, 422})


# ── Retry helper ───────────────────────────────────────────────────────

def _request_with_retry(
    method: str,
    url: str,
    *,
    timeout: int = SCRAPER_DEFAULT_TIMEOUT,
    max_retries: int = SCRAPER_MAX_RETRIES,
    **kwargs,
) -> requests.Response:
    """
    HTTP request with exponential backoff on transient failures / 429s.
    Permanent errors (403, 404, etc.) are raised immediately.
    """
    session = _get_session()
    last_exc = None

    for attempt in range(max_retries):
        try:
            resp = session.request(method, url, timeout=timeout, **kwargs)

            # Rate limit — back off and retry
            if resp.status_code == 429:
                wait = SCRAPER_BASE_BACKOFF * (2 ** attempt)
                log.warning("429 from %s — backing off %.1fs", url, wait)
                time.sleep(wait)
                continue

            # Permanent client errors — don't waste time retrying
            if resp.status_code in _NON_RETRYABLE_STATUS:
                resp.raise_for_status()

            resp.raise_for_status()
            return resp

        except requests.HTTPError as exc:
            # If it was a non-retryable status, raise immediately
            if exc.response is not None and exc.response.status_code in _NON_RETRYABLE_STATUS:
                raise
            # Otherwise it's retryable (5xx, etc.)
            last_exc = exc
            wait = SCRAPER_BASE_BACKOFF * (2 ** attempt)
            log.warning(
                "Request to %s failed (attempt %d/%d): %s — retrying in %.1fs",
                url, attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

        except requests.RequestException as exc:
            last_exc = exc
            wait = SCRAPER_BASE_BACKOFF * (2 ** attempt)
            log.warning(
                "Request to %s failed (attempt %d/%d): %s — retrying in %.1fs",
                url, attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    raise last_exc  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════════
# Scraper implementations
# ═══════════════════════════════════════════════════════════════════════

def scrape_reddit(source: dict) -> int:
    """Scrape a subreddit via Reddit's public JSON API."""
    url = source["url"]
    limit = source.get("max_items", SCRAPER_MAX_ITEMS_PER_SOURCE)
    if "?limit=" not in url:
        url += f"?limit={limit}"

    name = source["name"]
    log.info("[Reddit] Scraping: %s", name)

    try:
        resp = _request_with_retry("GET", url)
        data = resp.json()
        count = 0
        with get_connection() as conn:
            for post in data.get("data", {}).get("children", []):
                pd = post["data"]
                title = pd.get("title", "")
                if not title:
                    continue
                selftext = pd.get("selftext", "")
                post_url = pd.get(
                    "url",
                    f"https://www.reddit.com{pd.get('permalink', '')}",
                )
                raw = f"Title: {title}\n\nContent: {selftext}".strip()
                res = ingest_opportunity(name, raw, post_url, conn=conn)
                if res["status"] == "inserted":
                    count += 1
        log.info("[Reddit] %s → %d new items ingested.", name, count)
        return count
    except requests.HTTPError as exc:
        log.warning("[Reddit] %s returned HTTP %s — skipping.",
                    name, exc.response.status_code if exc.response else "?")
        return 0
    except Exception as exc:
        log.error("[Reddit] Failed to scrape %s: %s", name, exc)
        return 0


def scrape_hacker_news(source: dict) -> int:
    """Scrape Hacker News via the Firebase API."""
    name = source["name"]
    limit = source.get("max_items", SCRAPER_MAX_ITEMS_PER_SOURCE)
    log.info("[HN] Scraping: %s", name)

    try:
        resp = _request_with_retry("GET", source["url"])
        story_ids = resp.json()[:limit]
        count = 0
        with get_connection() as conn:
            for sid in story_ids:
                try:
                    sr = _request_with_retry(
                        "GET",
                        f"https://hacker-news.firebaseio.com/v0/item/{sid}.json",
                        timeout=8,
                    )
                    sd = sr.json()
                    if not sd:
                        continue
                    title = sd.get("title", "")
                    item_url = sd.get("url", f"https://news.ycombinator.com/item?id={sid}")
                    raw = f"Title: {title}\n\nContent: {sd.get('text', '')}".strip()
                    res = ingest_opportunity(name, raw, item_url, conn=conn)
                    if res["status"] == "inserted":
                        count += 1
                except Exception as exc:
                    log.debug("[HN] Skipped story %s: %s", sid, exc)
        log.info("[HN] %s → %d new items ingested.", name, count)
        return count
    except Exception as exc:
        log.error("[HN] Failed to scrape %s: %s", name, exc)
        return 0


def scrape_html_batch(sources: list[dict]) -> int:
    """
    Scrape multiple HTML sources using a SINGLE shared Playwright browser.
    Falls back gracefully if Playwright is not installed.
    """
    if not sources:
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning(
            "Playwright not installed — skipping %d HTML sources. "
            "Install with: pip install playwright && playwright install chromium",
            len(sources),
        )
        return 0

    total = 0
    log.info("[Playwright] Opening browser for %d HTML source(s)…", len(sources))

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(user_agent=DEFAULT_HEADERS["User-Agent"])

            for source in sources:
                if not source.get("enabled", True):
                    continue
                try:
                    total += _scrape_single_html(source, context)
                except Exception as exc:
                    log.error("[Playwright] Error on %s: %s", source["name"], exc)

                # Per-source rate limit
                rate = source.get("rate_limit_ms", SCRAPER_DEFAULT_RATE_LIMIT * 1000)
                time.sleep(rate / 1000)

            browser.close()
    except Exception as exc:
        log.error("[Playwright] Browser-level failure: %s", exc)

    return total


def _scrape_single_html(source: dict, browser_context) -> int:
    """Scrape one HTML source inside an existing browser context."""
    name = source["name"]
    log.info("[HTML] Scraping: %s", name)

    page = browser_context.new_page()
    try:
        page.goto(
            source["url"],
            wait_until="domcontentloaded",
            timeout=SCRAPER_PLAYWRIGHT_TIMEOUT,
        )

        # Cloudflare detection — wait longer if challenged
        title = page.title()
        if any(kw in title for kw in ("Just a moment", "Attention Required", "Cloudflare")):
            log.info("[HTML] Cloudflare challenge on %s — waiting 12s…", name)
            page.wait_for_timeout(12_000)

        html = page.content()
    finally:
        page.close()

    soup = BeautifulSoup(html, "html.parser")

    # Use custom selectors if provided, otherwise fall back to generic
    selectors = source.get("css_selectors")
    if selectors:
        items = []
        for sel in selectors:
            items.extend(soup.select(sel))
    else:
        items = soup.find_all(["h2", "h3", "a", "article", "li"])

    count = 0
    seen: set[str] = set()

    with get_connection() as conn:
        for item in items[:40]:
            text = item.get_text(strip=True)
            if len(text) < SCRAPER_MIN_CONTENT_LENGTH or text in seen:
                continue
            seen.add(text)

            url = source["url"]
            if item.name == "a" and item.has_attr("href"):
                href = item["href"]
                url = href if href.startswith("http") else source["url"].rstrip("/") + "/" + href.lstrip("/")

            res = ingest_opportunity(name, text, url, conn=conn)
            if res["status"] == "inserted":
                count += 1

    log.info("[HTML] %s → %d new items ingested.", name, count)
    return count


def scrape_discord(source: dict) -> int:
    """
    Scrape Discord channel messages via user token.

    ⚠️  WARNING: This uses a Discord User Token, which is against
    Discord's Terms of Service.  Use at your own risk — your account
    may be terminated.  The token is never logged or transmitted
    anywhere except to Discord's own API.
    """
    name = source["name"]
    log.info("[Discord] Evaluating: %s", name)

    token = DISCORD_USER_TOKEN
    if not token or token == "your_discord_user_token":
        log.info("[Discord] Skipped — DISCORD_USER_TOKEN not configured.")
        return 0

    channel_id = source.get("channel_id")
    if not channel_id:
        url = source.get("url", "")
        if "channels/" in url:
            channel_id = url.rstrip("/").split("/")[-1]
        else:
            log.warning("[Discord] No channel_id for %s — skipping.", name)
            return 0

    headers = {
        "Authorization": token,
        "Content-Type": "application/json",
        "User-Agent": DEFAULT_HEADERS["User-Agent"],
    }

    limit = source.get("max_items", SCRAPER_MAX_ITEMS_PER_SOURCE)

    try:
        req_url = f"https://discord.com/api/v9/channels/{channel_id}/messages?limit={limit}"
        resp = _request_with_retry("GET", req_url, headers=headers)

        messages = resp.json()
        count = 0
        with get_connection() as conn:
            for msg in messages:
                content = msg.get("content", "")
                if len(content) < SCRAPER_MIN_CONTENT_LENGTH:
                    continue
                msg_id = msg.get("id")
                msg_url = f"https://discord.com/channels/@me/{channel_id}/{msg_id}"
                res = ingest_opportunity(name, content, msg_url, conn=conn)
                if res["status"] == "inserted":
                    count += 1

        log.info("[Discord] %s → %d new items ingested.", name, count)
        return count
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response else "?"
        log.warning("[Discord] %s returned HTTP %s — skipping.", name, status)
        return 0
    except Exception as exc:
        log.error("[Discord] Failed on %s: %s", name, exc)
        return 0


async def scrape_telegram_batch(telegram_sources: list[dict]) -> int:
    """Scrape all Telegram channels in one authenticated session."""
    api_id = TELEGRAM_API_ID
    api_hash = TELEGRAM_API_HASH

    if not api_id or not api_hash or api_id == "your_telegram_api_id":
        log.info("[Telegram] Skipped — API credentials not configured.")
        return 0

    try:
        from telethon import TelegramClient
    except ImportError:
        log.warning("[Telegram] telethon not installed — skipping.")
        return 0

    session_path = str(BASE_DIR / "alphabridge_tg.session")
    client = TelegramClient(session_path, int(api_id), api_hash)

    total = 0
    try:
        await client.start()
        log.info("[Telegram] Authenticated successfully.")

        for src in telegram_sources:
            if not src.get("enabled", True):
                continue
            handle = src.get("handle", "").replace("@", "")
            if not handle:
                continue

            limit = src.get("max_items", 10)
            log.info("[Telegram] Scraping channel: %s", handle)

            try:
                with get_connection() as conn:
                    async for message in client.iter_messages(handle, limit=limit):
                        if not message.message:
                            continue
                        res = ingest_opportunity(
                            src["name"],
                            message.message,
                            f"https://t.me/{handle}/{message.id}",
                            conn=conn,
                        )
                        if res["status"] == "inserted":
                            total += 1
            except Exception as exc:
                log.error("[Telegram] Error on %s: %s", handle, exc)

    except Exception as exc:
        log.error("[Telegram] Client initialization failed: %s", exc)
    finally:
        await client.disconnect()

    log.info("[Telegram] Total ingested from all channels: %d", total)
    return total


def scrape_web_search(sources: list[dict]) -> int:
    """
    Discovery scraper — uses curated search queries to find opportunities
    that aren't on any predefined source list.

    Each source in sources.json with type "web_search" has:
    - name: human-readable label
    - queries: list of search query templates
    - max_results_per_query: cap per query
    - rotate: how many queries to execute per cycle
    """
    if not sources:
        return 0

    try:
        from src.web_search import discover_opportunities
    except ImportError:
        log.warning("web_search module not available — skipping web discovery.")
        return 0

    total = 0
    for source in sources:
        if not source.get("enabled", True):
            continue

        name = source.get("name", "Web Discovery")
        log.info("[WebSearch] Running discovery: %s", name)

        results = discover_opportunities(
            queries=source.get("queries", []),
            max_results=source.get("max_results_per_query", 5),
            rotate=source.get("rotate", 3),
        )

        with get_connection() as conn:
            for item in results:
                res = ingest_opportunity(
                    item["source_name"],
                    item["raw_content"],
                    item["original_url"],
                    conn=conn,
                )
                if res["status"] == "inserted":
                    total += 1

        log.info("[WebSearch] %s → %d new items ingested.", name, total)

    return total


# ═══════════════════════════════════════════════════════════════════════
# Orchestrator
# ═══════════════════════════════════════════════════════════════════════

_PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _sort_by_priority(sources: list[dict]) -> list[dict]:
    return sorted(
        sources,
        key=lambda s: _PRIORITY_ORDER.get(s.get("priority", "low"), 2),
    )


def run_scrapers() -> int:
    """
    Master orchestrator — loads sources.json and dispatches to scrapers.

    Returns the total number of newly ingested items.
    """
    if not SOURCES_FILE.exists():
        log.error("Cannot find sources file at %s", SOURCES_FILE)
        return 0

    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    sources = data.get("sources", {})
    total = 0

    # ── Reddit (sequential with rate-limit delays) ──
    # Reddit aggressively rate-limits parallel requests. Sequential is safer.
    reddit_sources = _sort_by_priority(
        [s for s in sources.get("reddit", []) if s.get("type") == "api_json" and s.get("enabled", True)]
    )
    for src in reddit_sources:
        total += scrape_reddit(src)
        time.sleep(SCRAPER_DEFAULT_RATE_LIMIT)

    # ── Forums — API-based (sequential) ──
    api_forums = _sort_by_priority(
        [s for s in sources.get("forums", []) if s.get("type") == "api_json" and s.get("enabled", True)]
    )
    for src in api_forums:
        total += scrape_hacker_news(src)
        time.sleep(SCRAPER_DEFAULT_RATE_LIMIT)

    # ── Forums — HTML scrape (sequential, shared browser) ──
    html_forums = _sort_by_priority(
        [s for s in sources.get("forums", []) if s.get("type") == "html_scrape" and s.get("enabled", True)]
    )
    total += scrape_html_batch(html_forums)

    # ── Discord ──
    discord_sources = _sort_by_priority(
        [s for s in sources.get("discord", []) if s.get("type") == "discord_client" and s.get("enabled", True)]
    )
    for src in discord_sources:
        total += scrape_discord(src)
        time.sleep(SCRAPER_DEFAULT_RATE_LIMIT)

    # ── Telegram (async) ──
    tg_sources = [
        s for s in sources.get("telegram", [])
        if s.get("type") == "telegram_client" and s.get("enabled", True)
    ]
    if tg_sources:
        total += asyncio.run(scrape_telegram_batch(tg_sources))

    # ── Web Search Discovery (runs LAST — dedup cache already warm) ──
    if WEB_SEARCH_ENABLED:
        web_sources = _sort_by_priority(
            [s for s in sources.get("web_search", [])
             if s.get("type") == "web_search" and s.get("enabled", True)]
        )
        if web_sources:
            total += scrape_web_search(web_sources)
    else:
        log.debug("Web search discovery disabled via config.")

    log.info("═══ Ingestion complete: %d new opportunities across all sources. ═══", total)
    return total


if __name__ == "__main__":
    run_scrapers()
