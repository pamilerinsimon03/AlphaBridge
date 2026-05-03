# AlphaBridge

**AlphaBridge** is an automated, zero-cost Open Source Intelligence (OSINT) data pipeline. It is designed to aggregate early-stage, lucrative online opportunities (beta testing, micro-economies, remote gigs, crypto airdrops) from niche internet corners, evaluate them via LLM for legitimacy and geographical viability, and deliver a curated weekly digest directly to your Telegram.

The goal is to defeat the **"Casted Phenomenon"**—discovering alpha before it reaches mainstream social media, gets saturated, or starts geo-blocking.

---

## 🚀 Key Features

* **Zero Infrastructure Cost**: Runs completely on free tiers (local execution, SQLite, free-tier LLM APIs, Telegram Bot API).
* **Intelligence Engine**: Uses Google's Gemini models (via the new `google-genai` SDK) to act as a ruthless gatekeeper. It identifies fluff, rates lucrative potential, and flags scams.
* **Web Search Grounding**: Integrates DuckDuckGo discovery and Gemini Grounding (Google Search) to auto-verify opportunities and automatically reject confirmed scams.
* **The "Casted" Algorithm**: Tracks mention counts and post age. If an opportunity is mentioned across multiple sources or is too old, it is marked as saturated and filtered out.
* **Smart Deduplication**: Utilizes a local SQLite Memory Bank with cryptographic hashes to ensure you never receive the same opportunity twice.
* **Adaptive Rate Limiting**: Gracefully handles API rate limits with intelligent cooldowns and model fallbacks (e.g., cascading from Flash Lite to Flash).

---

## 🧠 System Architecture

AlphaBridge operates in four distinct phases:

1. **Ingestion Engine (`src/scrapers.py`)**: Fetches raw data from predefined target endpoints (APIs and HTML). Designed to be highly modular.
2. **Memory Bank (`src/database.py`)**: A local SQLite database (`alphabridge.db`) that deduplicates items and applies the Casted Algorithm.
3. **Intelligence Engine (`src/intelligence_engine.py`)**: Queries fresh items and passes them to the Gemini LLM. The LLM returns a strict JSON object detailing the category, geo-viability, scam probability, and lucrative score.
4. **Delivery Bridge (`src/delivery_bridge.py`)**: Queries the database for high-signal, low-scam, evaluated opportunities, formats them into a clean Markdown digest, and transmits them via Telegram.

---

## 🛠️ Prerequisites

* Python 3.10+
* A Telegram Bot Token (via [@BotFather](https://t.me/botfather))
* A Telegram Chat ID
* Google Gemini API Key

---

## 📦 Installation

1. **Clone the repository:**

   ```bash
   git clone https://github.com/yourusername/alphabridge.git
   cd alphabridge
   ```

2. **Create and activate a virtual environment:**

   ```bash
   python -m venv venv
   # On Windows:
   .\venv\Scripts\activate
   # On macOS/Linux:
   source venv/bin/activate
   ```

3. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

4. **Install spaCy language model (optional, for NLP priority scoring):**

   ```bash
   python -m spacy download en_core_web_sm
   ```

---

## ⚙️ Configuration

Copy the example environment file:

```bash
cp .env.example .env
```

Open `.env` and fill in your keys:

```ini
# --- Required ---
GEMINI_API_KEY="your_api_key_here"
TELEGRAM_BOT_TOKEN="your_telegram_bot_token_here"
TELEGRAM_CHAT_ID="your_telegram_chat_id_here"

# --- Optional (Model Fallbacks & Customization) ---
GEMINI_BULK_MODEL="gemini-2.5-flash-lite"
GEMINI_PRIMARY_MODEL="gemini-2.0-flash"
GEMINI_PREMIUM_MODEL="gemini-2.5-flash"

DELIVERY_CADENCE="weekly" # Or "daily"
```

*Note: AlphaBridge natively supports fallback LLM providers (e.g., Groq, OpenRouter) if Gemini is heavily rate-limited.*

---

## 🕹️ Usage

AlphaBridge relies on a single Master Orchestrator (`main.py`). You can run the entire pipeline at once, or run specific phases.

```bash
# Run the full pipeline (Ingest → Evaluate → Deliver)
python main.py

# Run specific modes
python main.py --mode daily      # Ingest + Evaluate only (no delivery)
python main.py --mode weekly     # Deliver only
python main.py --mode ingest     # Scrapers only
python main.py --mode evaluate   # Intelligence Engine only
python main.py --mode deliver    # Delivery Bridge only

# Dry run (print execution steps without running)
python main.py --dry-run
```

### Automation (Cron / Task Scheduler)

Since AlphaBridge is headless, it is best run on a schedule.

* Run `python main.py --mode daily` every day via cron to build up evaluated opportunities.
* Run `python main.py --mode weekly` every Friday to send the curated digest.

---

## 📂 Project Structure

```text
AlphaBridge/
├── main.py                    # Master orchestrator CLI
├── requirements.txt           # Python dependencies
├── .env.example               # Template for environment variables
├── sources.json               # JSON configuration of scraper targets
├── alphabridge_prd.md         # Product Requirements Document
└── src/
    ├── config.py              # Centralized configuration & env loaders
    ├── database.py            # SQLite schema & Memory Bank operations
    ├── scrapers.py            # The Ingestion Engine
    ├── intelligence_engine.py # The LLM gatekeeper & JSON parsing
    ├── delivery_bridge.py     # Telegram formatting and transmission
    ├── web_search.py          # DDG Discovery integration
    └── logger.py              # Centralized application logging
```

---

## 🛡️ License & Disclaimers

* **Not Financial Advice:** AlphaBridge aggregates public web data. Always DYOR (Do Your Own Research) before interacting with any online opportunity, especially Crypto/Web3 tasks.
* **API Quotas:** If deploying on a server, monitor your Gemini and Telegram API usage to ensure you stay within the free-tier boundaries.
