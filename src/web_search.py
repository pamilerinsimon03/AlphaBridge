"""
Web Search Module — DuckDuckGo-powered discovery and research.

Serves two pipeline layers:

1. **Ingestion (Discovery):** Executes curated search queries to find
   opportunities beyond AlphaBridge's predefined source list.  Results
   are normalised to the same format ``ingest_opportunity()`` expects.

2. **Intelligence (Enrichment):** Builds research context from web
   searches so the LLM can verify claims, check scam reports, and
   confirm geo-viability before scoring.

Architecture notes
------------------
- Lazy-loaded ``DDGS()`` singleton  (same pattern as ``_get_client()``
  in intelligence_engine.py).
- Respects ``WEB_SEARCH_RATE_LIMIT`` between searches.
- Returns empty results gracefully on any failure — never blocks the
  pipeline.
"""

import random
import re
import time
from typing import Optional

from src.config import (
    WEB_SEARCH_ENABLED,
    WEB_SEARCH_MAX_RESULTS,
    WEB_SEARCH_RATE_LIMIT,
    WEB_SEARCH_TIMEOUT,
    WEB_SEARCH_MAX_QUERIES_PER_CYCLE,
)
from src.logger import get_logger

log = get_logger("web_search")


# ── Lazy singleton DDGS client ────────────────────────────────────────

_ddgs_instance = None


def _get_ddgs():
    """Return a cached DDGS client instance."""
    global _ddgs_instance
    if _ddgs_instance is None:
        try:
            from ddgs import DDGS
            _ddgs_instance = DDGS()
            log.debug("Initialized DDGS client.")
        except ImportError:
            log.warning(
                "ddgs not installed — web search disabled. "
                "Install with: pip install ddgs"
            )
            return None
    return _ddgs_instance


# ═══════════════════════════════════════════════════════════════════════
# Low-level search
# ═══════════════════════════════════════════════════════════════════════

def search_ddg(
    query: str,
    max_results: int = WEB_SEARCH_MAX_RESULTS,
    region: str = "wt-wt",
) -> list[dict]:
    """
    Execute a single DuckDuckGo text search with error handling.

    Returns a list of dicts with keys: ``title``, ``href``, ``body``.
    Returns an empty list on any failure.
    """
    if not WEB_SEARCH_ENABLED:
        return []

    ddgs = _get_ddgs()
    if ddgs is None:
        return []

    try:
        results = list(ddgs.text(
            query,
            max_results=max_results,
            region=region,
        ))
        log.debug("DDG search '%s' → %d results.", query, len(results))
        return results

    except Exception as exc:
        exc_name = type(exc).__name__
        if "ratelimit" in exc_name.lower() or "ratelimit" in str(exc).lower():
            log.warning("DDG rate limited on query '%s' — skipping.", query)
        else:
            log.error("DDG search failed for '%s': %s", query, exc)
        return []


# ═══════════════════════════════════════════════════════════════════════
# Discovery Layer  (for Ingestion Engine)
# ═══════════════════════════════════════════════════════════════════════

def discover_opportunities(
    queries: list[dict],
    max_results: int = WEB_SEARCH_MAX_RESULTS,
    rotate: int = 3,
) -> list[dict]:
    """
    Execute curated search queries and return normalised results
    ready for Memory Bank ingestion.

    Parameters
    ----------
    queries : list[dict]
        Each dict has at minimum ``q`` (the query string) and
        optionally ``region`` (DDG region code, default "wt-wt").
    max_results : int
        Max results per individual query.
    rotate : int
        Number of queries to randomly sample from the list per cycle.
        Prevents DDG rate-limiting and keeps searches varied.

    Returns
    -------
    list[dict]
        Each dict has: ``source_name``, ``raw_content``, ``original_url``.
    """
    if not WEB_SEARCH_ENABLED or not queries:
        return []

    # Rotate: randomly pick a subset of queries for this cycle
    selected = queries if len(queries) <= rotate else random.sample(queries, rotate)

    results = []
    queries_used = 0

    for q_config in selected:
        if queries_used >= WEB_SEARCH_MAX_QUERIES_PER_CYCLE:
            log.info("Reached max queries per cycle (%d) — stopping discovery.",
                     WEB_SEARCH_MAX_QUERIES_PER_CYCLE)
            break

        query_str = q_config.get("q", "")
        if not query_str:
            continue

        region = q_config.get("region", "wt-wt")
        raw_results = search_ddg(query_str, max_results=max_results, region=region)
        queries_used += 1

        for r in raw_results:
            title = r.get("title", "").strip()
            body = r.get("body", "").strip()
            href = r.get("href", "").strip()

            if not title or not href:
                continue

            # Normalise to ingestion format
            raw_content = f"Title: {title}\n\nContent: {body}"
            results.append({
                "source_name": f"Web Discovery",
                "raw_content": raw_content,
                "original_url": href,
            })

        # Rate limit between searches
        time.sleep(WEB_SEARCH_RATE_LIMIT)

    log.info("Web discovery: %d results from %d queries.", len(results), queries_used)
    return results


# ═══════════════════════════════════════════════════════════════════════
# Research Layer  (for Intelligence Engine)
# ═══════════════════════════════════════════════════════════════════════

# Keywords to focus research queries on verification & legitimacy
_RESEARCH_TEMPLATES = [
    '"{entity}" scam OR fraud OR review',
    '"{entity}" legitimate OR payout OR payment proof',
    '"{entity}" Nigeria OR worldwide OR global access',
]


def _extract_key_entity(raw_content: str) -> Optional[str]:
    """
    Extract the most likely platform/opportunity name from raw content.

    Heuristic: take the title line if present, otherwise the first
    meaningful phrase (skip generic words).
    """
    # Try to grab the title
    title_match = re.search(r"Title:\s*(.+?)(?:\n|$)", raw_content)
    if title_match:
        title = title_match.group(1).strip()
        # Clean common prefixes
        for prefix in ("Title:", "Re:", "re:", "[", "("):
            title = title.lstrip(prefix).strip()
        # Take the first meaningful chunk (up to ~60 chars)
        if len(title) > 60:
            title = title[:60].rsplit(" ", 1)[0]
        if len(title) >= 5:
            return title

    # Fallback: first line with substantial content
    for line in raw_content.split("\n"):
        line = line.strip()
        if len(line) >= 10:
            return line[:60].rsplit(" ", 1)[0]

    return None


def research_opportunity(raw_content: str) -> str:
    """
    Build a research context string by searching the web for
    information about the opportunity described in raw_content.

    Returns a formatted string suitable for injection into an LLM
    prompt, or an empty string if no research could be performed.
    """
    if not WEB_SEARCH_ENABLED:
        return ""

    entity = _extract_key_entity(raw_content)
    if not entity:
        log.debug("Could not extract entity for research — skipping.")
        return ""

    log.debug("Researching entity: '%s'", entity)

    all_results = []
    for template in _RESEARCH_TEMPLATES:
        query = template.format(entity=entity)
        results = search_ddg(query, max_results=3)
        all_results.extend(results)

        # Rate limit between research queries
        time.sleep(WEB_SEARCH_RATE_LIMIT)

    if not all_results:
        return ""

    return format_search_context(all_results)


def format_search_context(results: list[dict]) -> str:
    """
    Convert raw DDG search results into a clean text block
    suitable for LLM prompt injection.

    Deduplicates by URL and limits to the top results.
    """
    if not results:
        return ""

    seen_urls: set[str] = set()
    lines = ["Web Research Results:"]

    for r in results:
        url = r.get("href", "")
        if url in seen_urls:
            continue
        seen_urls.add(url)

        title = r.get("title", "No title")
        body = r.get("body", "")

        lines.append(f"\n• [{title}]")
        if body:
            lines.append(f"  {body[:300]}")
        if url:
            lines.append(f"  Source: {url}")

    return "\n".join(lines)
