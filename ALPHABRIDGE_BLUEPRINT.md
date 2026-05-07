# AlphaBridge: Enterprise-Grade Technical Blueprint

## 1. Executive Summary & Vision
This blueprint outlines the complete architectural overhaul of **AlphaBridge** into a world-class, enterprise-grade Open Source Intelligence (OSINT) data pipeline. The singular directive is to maintain a **100% zero-cost operation** while delivering highly reliable, scalable, and flawless execution.

By leveraging ephemeral free-tier cloud environments, edge databases, waterfall LLM fallback strategies, and a highly modular architecture, AlphaBridge will transcend its current local-only limitations. It is designed to autonomously hunt, evaluate, and deliver lucrative digital opportunities without human intervention.

---

## 2. The Zero-Cost "Enterprise" Tech Stack

To achieve high availability and state permanence without cost, we replace the local-only approach with a decoupled, cloud-native architecture.

*   **Orchestration & Compute:** **GitHub Actions**
    *   *Why:* Provides free, scheduled (cron) execution environments. Supports complex matrices, secrets management, and has native support for headless browsers (Playwright).
*   **Database & State Management:** **Turso (Edge SQLite)**
    *   *Why:* GitHub Actions runners are ephemeral. A local SQLite DB would be lost after each run. Turso provides a generous free tier of serverless SQLite that persists perfectly across runs, offering remote state management with microsecond latency.
*   **Ingestion Engine (Scraping):** **HTTPX + BeautifulSoup4 + Playwright**
    *   *Why:* `HTTPX` handles fast, async scraping for static sites and APIs. `Playwright` acts as the heavy-lifter for JavaScript-rendered sites (React/Vue/SPAs) and can easily bypass basic bot-protection natively on GitHub Actions runners.
*   **Intelligence Engine (LLMs):** **Waterfall Strategy (Gemini → Groq → OpenRouter)**
    *   *Why:* Free APIs strictly enforce rate limits. AlphaBridge will use a cascading model. Primary: **Google Gemini 2.0 Flash** (deep reasoning). Fallback 1: **Groq (Llama 3)** (blazing fast, high free-tier limits). Fallback 2: **OpenRouter (Free Models)**.
*   **Delivery Channel:** **Plugin-Based Multi-Channel (Telegram / Discord / Email)**
    *   *Why:* Hardcoding Telegram is an anti-pattern. We will use an abstract `BaseNotifier` class so the system can broadcast to Telegram, Discord webhooks, or standard Email via free SMTP tiers (e.g., SendGrid/Resend) interchangeably.

---

## 3. Core Architectural Flow & Logic Pathways

AlphaBridge operates via an event-driven, pipeline-based flow.

### 3.1 Orchestration Layer (The Controller)
A Master GitHub Actions Cron workflow triggers at a defined interval. It handles dependency injection, connects to Turso, loads environment variables safely, and coordinates the sequential execution of the 4 Modules.

### 3.2 Module 1: Advanced Ingestion Engine
*   **Logic Flow:**
    1. Reads `targets.yaml` (abstracted target configurations, supporting API endpoints, RSS, and raw HTML).
    2. Identifies the required parser (Static vs Dynamic/JS).
    3. Executes requests asynchronously to maximize throughput.
    4. Extracts normalized data: `Source`, `Raw Text`, `Link`, `Hash(Link)`.
*   **Enterprise Touch:** Implements exponential backoff for failed requests and automatic rotation of User-Agents to prevent IP soft-bans.

### 3.3 Module 2: The Remote Memory Bank (Deduplication & GC)
*   **Logic Flow:**
    1. Receives normalized data and checks the cryptographic hash against the Turso Database.
    2. Uses the **"Casted" Algorithm:**
       * If Hash exists → Increment `Mention_Count`. If `Mention_Count > 3`, flag `Status = Casted`.
       * If Hash is new → Insert as `Status = Fresh`.
*   **Enterprise Touch (Automated Garbage Collection):** To keep the Turso DB small and fast, the system runs a pre-computation step that auto-deletes any record older than 30 days, or any `Casted` record older than 14 days.

### 3.4 Module 3: Resilient Intelligence Engine (The Filter)
*   **Logic Flow:**
    1. Fetches all `Fresh` opportunities from Turso in a batch.
    2. Constructs a strict, schema-enforced prompt via the `Pydantic` validation library.
    3. **The LLM Waterfall:** Attempts to parse via Gemini API. If an `HTTP 429 (Rate Limit)` or `500` is encountered, it seamlessly shifts the payload to Groq, and then OpenRouter.
    4. Parses the JSON response. If the LLM hallucinates an invalid JSON structure, it attempts an automated self-correction prompt before discarding.
    5. Updates Turso DB with `Scam_Probability`, `Geo_Viability`, and `Status = Evaluated`.

### 3.5 Module 4: Omnichannel Delivery Bridge
*   **Logic Flow:**
    1. Queries Turso for `Evaluated` items where `Geo_Viability == True` and `Scam_Probability <= 3`.
    2. Sorts locally by `Lucrative_Score` (DESC).
    3. Renders the data into a Markdown/HTML template.
    4. Iterates through configured plugins (Telegram, Discord) and transmits the payload.
    5. Marks items as `Delivered` in Turso.

---

## 4. Enterprise-Grade Capabilities

1.  **CI/CD Pipeline:** Code changes pushed to the repository automatically run unit tests, linting (`ruff`), and type-checking (`mypy`) via GitHub Actions before merging.
2.  **Telemetry & Alerting:** Instead of silent failures, critical crashes (e.g., Turso DB connection failure, all LLM fallbacks depleted) send a high-priority "System Degraded" alert directly to the admin's Telegram.
3.  **Dependency Isolation:** Uses `uv` or `Poetry` instead of plain `pip` to ensure deterministic, lockfile-based builds. This ensures the environment never breaks due to an upstream library update.

---

## 5. Potential Vulnerabilities & Mitigation Strategies

| Vulnerability / Risk | Impact | Mitigation Strategy |
| :--- | :--- | :--- |
| **Cloud Execution Timeout** | GitHub Actions limits runs to 6 hours. If scraping hangs, the entire run fails. | Implement strict per-source timeouts (e.g., max 30s per URL) using `asyncio.wait_for`. Process sources in parallel batches. |
| **Bot Detection (Cloudflare/DDoS-Guard)** | IP blocking of GitHub Actions servers (Microsoft IPs are heavily monitored). | Use headless Playwright with `playwright-stealth` plugins. For extreme blocks, fallback to free tier rotating proxies (if required) or simply skip and log an alert. |
| **LLM Rate Limits & API Bans** | Constant hitting of Gemini free limits results in pipeline stalling or account bans. | The **Waterfall Architecture**. Hard limit Gemini to *X* RPM. Sleep and fallback automatically. Caching identical evaluation requests. |
| **Schema Hallucination** | The LLM returns broken JSON, crashing the parser. | Use the `Instructor` library or Pydantic to strictly enforce LLM JSON output. Add a retry-loop that feeds the error back to the LLM for self-correction. |
| **Database Connection Failure** | Network blips cause Turso connection drops during a run. | Implement robust retry-logic (Tenacity library) around all DB transactions. Use atomic batch updates instead of row-by-row commits. |
