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


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_csv(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    values = []
    for item in raw.split(","):
        item = item.strip()
        if item and item not in values:
            values.append(item)
    return tuple(values)

# ── Paths ──────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "alphabridge.db"
SOURCES_FILE = BASE_DIR / "sources.json"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ── API Keys ───────────────────────────────────────────────────────────
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
TELEGRAM_API_ID: str = os.getenv("TELEGRAM_API_ID", "")
TELEGRAM_API_HASH: str = os.getenv("TELEGRAM_API_HASH", "")
DISCORD_USER_TOKEN: str = os.getenv("DISCORD_USER_TOKEN", "")

# ── Gemini Model Configuration ─────────────────────────────────────────
# Keep model names env-configurable because free-tier quotas and model
# availability change over time. The default chain favors cheap/high-quota
# models first and reserves 2.5 Flash for harder final checks.
GEMINI_BULK_MODEL: str = os.getenv("GEMINI_BULK_MODEL", "gemini-2.5-flash-lite")
GEMINI_PRIMARY_MODEL: str = os.getenv("GEMINI_PRIMARY_MODEL", "gemini-2.0-flash")
GEMINI_PREMIUM_MODEL: str = os.getenv("GEMINI_PREMIUM_MODEL", "gemini-2.5-flash")
EVAL_MODEL_CHAIN: tuple[str, ...] = _env_csv(
    "EVAL_MODEL_CHAIN",
    f"{GEMINI_BULK_MODEL},{GEMINI_PRIMARY_MODEL},{GEMINI_PREMIUM_MODEL}",
)

# Optional OpenAI-compatible fallback providers. They are used only when keys
# are configured, and only after Gemini models are unavailable/rate-limited.
OPENROUTER_MODEL: str = os.getenv("OPENROUTER_MODEL", "openrouter/free")
OPENROUTER_BASE_URL: str = os.getenv(
    "OPENROUTER_BASE_URL",
    "https://openrouter.ai/api/v1",
)
GROQ_MODEL: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
GROQ_BASE_URL: str = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
EVAL_EXTERNAL_PROVIDER_CHAIN: tuple[str, ...] = _env_csv(
    "EVAL_EXTERNAL_PROVIDER_CHAIN",
    "groq,openrouter",
)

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
EVAL_BATCH_SIZE: int = _env_int("EVAL_BATCH_SIZE", 25)
EVAL_BACKLOG_SCAN_LIMIT: int = _env_int("EVAL_BACKLOG_SCAN_LIMIT", 2000)
EVAL_RULE_REJECT_LIMIT: int = _env_int("EVAL_RULE_REJECT_LIMIT", 300)
EVAL_LLM_MIN_TRIAGE_SCORE: int = _env_int("EVAL_LLM_MIN_TRIAGE_SCORE", 4)
EVAL_GROUNDING_MIN_TRIAGE_SCORE: int = _env_int("EVAL_GROUNDING_MIN_TRIAGE_SCORE", 8)
EVAL_INITIAL_DELAY: float = _env_float("EVAL_INITIAL_DELAY", 2.0)
EVAL_RATE_LIMIT_DELAY: float = _env_float("EVAL_RATE_LIMIT_DELAY", 15.0)
EVAL_RATE_LIMIT_COOLDOWN: float = _env_float("EVAL_RATE_LIMIT_COOLDOWN", 30.0)
EVAL_MAX_CONTENT_CHARS: int = _env_int("EVAL_MAX_CONTENT_CHARS", 4000)
EVAL_JSON_MAX_RETRIES: int = _env_int("EVAL_JSON_MAX_RETRIES", 2)

# ── Memory Bank / Casted Algorithm ─────────────────────────────────────
CASTED_MENTION_THRESHOLD: int = 5          # PRD says > 5
CASTED_AGE_DAYS: int = 14                  # PRD says > 14 days

# ── Delivery Tunables ─────────────────────────────────────────────────
DELIVERY_MAX_ITEMS: int = 10
DELIVERY_MIN_LUCRATIVE_SCORE: int = 6
DELIVERY_MAX_SCAM_PROBABILITY: int = 3
DELIVERY_PROMISING_MIN_LUCRATIVE_SCORE: int = _env_int(
    "DELIVERY_PROMISING_MIN_LUCRATIVE_SCORE",
    7,
)
DELIVERY_PROMISING_MAX_SCAM_PROBABILITY: int = _env_int(
    "DELIVERY_PROMISING_MAX_SCAM_PROBABILITY",
    4,
)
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
