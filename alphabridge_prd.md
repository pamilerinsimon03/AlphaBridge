# Product Requirements Document (PRD)

**Project Name:** AlphaBridge  
**Document Status:** Approved for Development  
**Target User:** Nigerian tech enthusiast / online opportunity seeker.

---

## 1. Executive Summary

### 1.1 Product Vision

AlphaBridge is an automated, zero-cost Open Source Intelligence (OSINT) data pipeline. It is designed to aggregate early-stage, lucrative online opportunities (beta testing, micro-economies, remote gigs) from obscure internet corners, evaluate them via LLM for legitimacy and geographical viability (specifically for a Nigerian user), and deliver a curated weekly digest.

### 1.2 The Problem

Users in emerging markets (specifically Nigeria) frequently miss out on lucrative online opportunities due to the **"Casted Phenomenon."** By the time an opportunity reaches mainstream social media, it is either saturated, its payout has dropped, or the platform has actively geo-restricted new signups.

### 1.3 The Solution

A headless, scheduled Python application that monitors niche internet sources, intelligently filters out scams and geo-blocks, tracks mention decay to identify if an opportunity is already saturated, and sends a summarized alert directly to the user's phone.

---

## 2. Goals & Success Metrics

### 2.1 Goals

- **Zero Infrastructure Cost:** The entire pipeline must run on 100% free tiers (local execution/free cloud, SQLite, free LLM API, free messaging API).
- **High Signal-to-Noise Ratio:** Eliminate 99% of web-scraping noise (scams, US-only jobs, useless chatter).
- **Complete Autonomy:** Once deployed, the system requires zero human intervention to scrape, evaluate, and deliver.

### 2.2 Success Metrics

- **Delivery:** Successfully sends 1 curated message per week containing at least 3–5 high-quality, viable opportunities.
- **False-Positive Rate:** Less than 5% of delivered opportunities are scams or explicitly block Nigerian users.
- **Execution Time:** The entire pipeline executes in under 15 minutes.

---

## 3. Scope & Boundaries

### 3.1 In Scope

- Modular web scrapers (API-based and HTML parsing)
- Local database management (SQLite) for duplicate tracking
- Integration with a free-tier LLM API (Gemini) for text analysis
- Integration with Telegram Bot API for delivery
- Basic error logging and graceful failure mechanisms

### 3.2 Out of Scope (Strict AI Boundaries)

- **NO graphical user interface (GUI) or web dashboard** — this is a headless backend script.
- **NO automated job application or account creation features**
- **NO paid APIs, cloud databases** (like AWS RDS or Firebase), or enterprise scraping tools
- **NO real-time or streaming data processing** (strictly batch processing)

---

## 4. Functional Requirements (Core Modules)

### 4.1 Module 1: The Ingestion Engine

- **Requirement 1.1:** The engine must accept a list of predefined target URLs/endpoints.
- **Requirement 1.2:** It must extract:
  - `Source_Name`
  - `Raw_Content`
  - `Original_URL`
  - `Timestamp`
- **Requirement 1.3:** The scraping logic must be highly modular so that if one source's HTML structure changes, it does not break the other scrapers.

### 4.2 Module 2: The Memory Bank

- **Requirement 2.1:** Must use SQLite to maintain a local database file (`alphabridge.db`).
- **Requirement 2.2 (Deduplication):** The system must generate a cryptographic hash (e.g., SHA-256) of the `Original_URL` or `Raw_Content` to prevent duplicate entries.
- **Requirement 2.3 (The Casted Algorithm):**
  - If an item is newly discovered → Save as `Status: Fresh`, `Mention_Count: 1`
  - If an item is discovered again → Increment `Mention_Count`
  - If `Mention_Count > 3` **OR** `First_Seen_Date > 14 days` → Update `Status: Casted` (Do not evaluate or send to user)

### 4.3 Module 3: The Intelligence Engine

- **Requirement 3.1:** Must only query the database for items where `Status == 'Fresh'`
- **Requirement 3.2:** Must pass the `Raw_Content` to the LLM API using a strictly formatted system prompt.
- **Requirement 3.3:** Must force the LLM to return a valid JSON object with the following schema:

    {
      "Category": "String",
      "Geo_Viability": true,
      "Scam_Probability": 1,
      "Lucrative_Score": 1,
      "Executive_Summary": "String"
    }

Where:

- `Category` = String  
- `Geo_Viability` = Boolean (`True` if accessible in Nigeria/Globally, `False` if explicitly restricted)  
- `Scam_Probability` = Integer (1–10, where 10 = guaranteed scam)  
- `Lucrative_Score` = Integer (1–10)  
- `Executive_Summary` = String (max 2 sentences)

- **Requirement 3.4:** Must update the database record with the LLM's JSON output and change `Status: Evaluated`

### 4.4 Module 4: The Delivery Bridge

- **Requirement 4.1:** Query the database for items where:
  - `Status == 'Evaluated'`
  - `Scam_Probability <= 3`
  - `Geo_Viability == True`

- **Requirement 4.2:** Rank the queried items descending by `Lucrative_Score`
- **Requirement 4.3:** Format the top 5–10 items into a Markdown string
- **Requirement 4.4:** Transmit the string via Telegram Bot API to a specific Chat ID
- **Requirement 4.5:** Update delivered items to `Status: Delivered` to prevent them from being sent again next week

---

## 5. Non-Functional Requirements

### Error Handling

- If the LLM API rate limits the system, it must pause (`sleep`) and retry rather than crashing.
- If a specific website blocks the scraper, log a warning and continue to the next site.

### Security

- API keys (LLM API, Telegram Token) **MUST** be stored in a local `.env` file and never hardcoded into the Python scripts.

### Extensibility

- Code must follow standard Python **PEP-8** guidelines with clear docstrings, allowing easy addition of new scraper modules later.

---

## 6. User Stories & Acceptance Criteria

### Epic: The Weekly Pipeline

#### User Story 1

**As the system, I need to fetch new posts so that I have data to analyze.**

**Acceptance Criteria:**  
Running the scraper file(s) populates the SQLite database with new rows. Duplicate links update the `Mention_Count` instead of creating new rows.

#### User Story 2

**As the system, I need to filter out scams and geo-blocks so that the user only sees viable Nigerian opportunities.**

**Acceptance Criteria:**  
Running the analyzer file(s) successfully sends "Fresh" items to the LLM and saves the returned JSON scores to the database. Items explicitly requiring **"US SSN"** or **"EU Residency"** receive `Geo_Viability: False`.

#### User Story 3

**As the user, I want a clean, ranked message sent to my phone every week so I can act on the alpha.**

**Acceptance Criteria:**  
Running the deliver file(s) sends a formatted Markdown message to Telegram. The message only contains items with low scam scores and `True` geo-viability.

---

## 7. AI Agent Execution Plan (Development Sequencing)

**To the AI Coding Agent reading this document, execute the build in the following strict order:**

### Phase 1 – Database & Models

Initialize the SQLite DB and define the schema.

### Phase 2 – LLM Integration

Build the prompt logic and JSON parsing using dummy text data to verify the LLM returns the exact required schema. (Replace with actual data after testing)

### Phase 3 – Delivery

Build the logic to query the DB and send a test message via Telegram.

### Phase 4 – Scrapers

Build the ingestion logic for 2–3 specific sources.

### Phase 5 – Orchestration

Create file to run Phases 4, 2, and 3 sequentially with proper error handling and logging.