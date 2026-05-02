"""
Centralized configuration for AlphaBridge.

All environment variables, paths, and tunables are loaded and validated
here once at import time.  Every other module imports from this file
instead of calling dotenv / os.getenv itself.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# ── Paths ──────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "alphabridge.db"
SOURCES_FILE = BASE_DIR / "sources.json"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ── API Keys ───────────────────────────────────────────────────────────
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_API_ID: str = os.getenv("TELEGRAM_API_ID", "")
TELEGRAM_API_HASH: str = os.getenv("TELEGRAM_API_HASH", "")
DISCORD_USER_TOKEN: str = os.getenv("DISCORD_USER_TOKEN", "")

# ── Gemini Model Configuration ─────────────────────────────────────────
# 2.0-flash has a much more generous free-tier quota, so it handles
# the bulk of evaluations.  2.5-flash is reserved for high-priority only.
GEMINI_PRIMARY_MODEL: str = "gemini-2.0-flash"
GEMINI_PREMIUM_MODEL: str = "gemini-2.5-flash"

# ── Scraper Tunables ───────────────────────────────────────────────────
SCRAPER_DEFAULT_TIMEOUT: int = 15          # seconds per HTTP request
SCRAPER_PLAYWRIGHT_TIMEOUT: int = 45_000   # ms for Playwright page load
SCRAPER_MAX_RETRIES: int = 3
SCRAPER_BASE_BACKOFF: float = 1.0          # seconds (doubles each retry)
SCRAPER_DEFAULT_RATE_LIMIT: float = 1.0    # seconds between requests to same domain
SCRAPER_MAX_ITEMS_PER_SOURCE: int = 15
SCRAPER_MIN_CONTENT_LENGTH: int = 50       # chars – skip very short content
SCRAPER_CONCURRENT_WORKERS: int = 4

# ── Intelligence Engine Tunables ───────────────────────────────────────
EVAL_BATCH_SIZE: int = 25                  # max items to evaluate per run
EVAL_INITIAL_DELAY: float = 2.0            # seconds between Gemini calls
EVAL_RATE_LIMIT_DELAY: float = 15.0        # seconds to wait after a 429
EVAL_RATE_LIMIT_COOLDOWN: float = 30.0     # seconds to wait before trying fallback model
EVAL_MAX_CONTENT_CHARS: int = 4000         # truncate raw content before sending
EVAL_JSON_MAX_RETRIES: int = 2             # retries for malformed JSON responses

# ── Memory Bank / Casted Algorithm ─────────────────────────────────────
CASTED_MENTION_THRESHOLD: int = 5          # PRD says > 5
CASTED_AGE_DAYS: int = 14                  # PRD says > 14 days

# ── Delivery Tunables ─────────────────────────────────────────────────
DELIVERY_MAX_ITEMS: int = 10
DELIVERY_MIN_LUCRATIVE_SCORE: int = 6
DELIVERY_MAX_SCAM_PROBABILITY: int = 3
DELIVERY_LOOKBACK_DAYS: int = 7            # only deliver items from last N days
DELIVERY_CADENCE: str = os.getenv("DELIVERY_CADENCE", "weekly")  # "daily" | "weekly"
TELEGRAM_MAX_MESSAGE_LENGTH: int = 4096

# ── Web Search Tunables ───────────────────────────────────────────────
WEB_SEARCH_ENABLED: bool = True                    # master kill switch for DDG search
WEB_SEARCH_MAX_RESULTS: int = 5                    # results per DDG query
WEB_SEARCH_TIMEOUT: int = 10                       # seconds per DDG search
WEB_SEARCH_RATE_LIMIT: float = 2.0                 # seconds between DDG searches
WEB_SEARCH_MAX_QUERIES_PER_CYCLE: int = 15         # total DDG queries per ingestion run

# ── Gemini Grounding ──────────────────────────────────────────────────
GEMINI_GROUNDING_ENABLED: bool = True              # use Google Search in evaluations
GEMINI_GROUNDING_MONTHLY_BUDGET: int = 4000        # stay safely under 5k free tier

# ── Request Headers ────────────────────────────────────────────────────
DEFAULT_HEADERS: dict = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}


def validate_key(name: str, value: str, placeholder: str = "") -> bool:
    """Return True if an env-var looks like a real credential."""
    if not value:
        return False
    if placeholder and value == placeholder:
        return False
    return True


def require_gemini() -> None:
    """Abort early if the Gemini API key is missing."""
    if not validate_key("GEMINI_API_KEY", GEMINI_API_KEY, "your_api_key_here"):
        print("FATAL: GEMINI_API_KEY is not configured in .env")
        sys.exit(1)
