# Project Blueprint: AlphaBridge

---

## 1. Project Overview

**Name:** AlphaBridge  

**Core Objective:**  
To build an automated, zero-cost Open Source Intelligence (OSINT) data pipeline. The system will aggregate early-stage, lucrative online opportunities from obscure internet corners, use an LLM to evaluate them for legitimacy and geographical viability (specifically for a Nigerian user), and deliver a ranked weekly digest.

**Primary Pain Point Solved:**  
Preventing the **"casted" phenomenon** — missing out on highly profitable waves (beta testing, micro-economies, remote gigs, arbitrage) because the information reached mainstream channels too late or became region-locked due to saturation.

---

## 2. Core System Modules & Logic Flow

The system is divided into four distinct modules that operate in a linear pipeline.

---

### Module 1: The Ingestion Engine (The Scourer)

**Purpose:**  
To fetch raw text and metadata from a dynamic list of URLs, APIs, and forums.

**Behavioral Logic:**

- It must be modular.
- The system should easily accept new data sources (a new subreddit, a new Discord channel, an RSS feed) without requiring a rewrite of the core engine.
- It must extract:
  - `Source Name`
  - `Raw Text / Content`
  - `Original Link`
  - `Timestamp`
- It operates passively on a schedule (e.g., runs every Sunday).

---

### Module 2: The Memory Bank (The Database)

**Purpose:**  
To store historical data, prevent duplicate AI processing, and track the **Decay / Casted** metric.

**Conceptual Schema (Entities Needed):**

- `Opportunity_ID` — Unique identifier  
- `Content_Hash` — A cryptographic hash of the content/URL to quickly identify duplicates  
- `First_Seen_Date` — When Alpha Bridge first discovered it  
- `Mention_Count` — How many times this opportunity has appeared across different sources  
- `Status` — `Fresh`, `Processing`, `Casted`, or `Rejected`

**Behavioral Logic (The "Casted" Algorithm):**

- When the Ingestion Engine finds an opportunity, it checks the Memory Bank.
- If new:
  - Save it
  - Mark as `Fresh`
  - Queue it for the Intelligence Engine
- If it already exists:
  - Increment the `Mention_Count`
- If:
  - `Mention_Count > 5` across different days  
  **OR**
  - `First_Seen_Date` is older than X weeks  

  → Automatically update `Status` to `Casted` to prevent it from reaching the user.

---

### Module 3: The Intelligence Engine (The Filter)

**Purpose:**  
To replace human reading and evaluation using an LLM via API.

**Behavioral Logic:**

- It only pulls data marked as `Fresh` from the Memory Bank.
- It feeds the raw text to the LLM with a strict, consistent system prompt.

**Required LLM Outputs (JSON format expected):**

    {
      "Category": "QA Testing | Crypto | AI Training | Unknown Niche",
      "Geo_Viability": true,
      "Scam_Probability": 1,
      "Lucrative_Score": 1,
      "Executive_Summary": "A concise 2-sentence breakdown"
    }

**Field Definitions:**

- `Category` → e.g., QA Testing, Crypto, AI Training, Unknown Niche
- `Geo_Viability` → Is this explicitly restricted to US/EU? Is it viable globally / in Nigeria?
- `Scam_Probability` → Score from 1–10 based on scam markers (upfront fees, MLMs, unrealistic guarantees, etc.)
- `Lucrative_Score` → Score from 1–10 based on estimated time-to-reward ratio
- `Executive_Summary` → A 2-sentence breakdown of what the user actually has to do to make money

**Post-Evaluation Logic:**

- Update the Memory Bank with returned scores
- Change `Status` to `Evaluated`

---

### Module 4: The Delivery Bridge (The Notifier)

**Purpose:**  
To compile the best opportunities and deliver them to the user.

**Behavioral Logic:**

- Query the Memory Bank for items that are:
  - `Evaluated`
  - Generated within the last 7 days

**Strict Filtering:**

- Drop anything where:
  - `Scam_Probability` is high  
  - `Geo_Viability` explicitly excludes Nigeria

**Ranking:**

- Sort remaining items by `Lucrative_Score` (Highest → Lowest)

**Output:**

- Format data into a clean, highly readable digest
- Push digest to a designated endpoint (e.g., a private Telegram Bot)

---

## 3. Product & Technical Constraints

### Zero-Cost Infrastructure

The system architecture must rely entirely on free-tier services:

- Local execution
- SQLite database
- Free-tier LLM APIs
- Free-tier notification APIs

### Extensibility

The code must remain highly modular.

If a specific scraping library breaks in the future, only the **Ingestion Module** should require fixing — not the entire app.

### Error Handling

The system must fail gracefully:

- If a website blocks scraping → log error and continue
- If LLM API times out → skip item and continue

The weekly digest must still be delivered even when partial failures occur.

---

## 4. Development Roadmap (For the AI Builder)

The AI builder must strictly follow these phases:

### Phase 1

Setup the environment, define the data models, and initialize the local database (**Memory Bank**).

### Phase 2

Build the Intelligence Engine (**API connections + JSON parsing logic**) using mock data to validate prompt engineering and scoring. (Replace with actual data after testing)

### Phase 3

Build the Delivery Bridge to ensure notifications successfully reach the user.

### Phase 4

Build the Ingestion Engine (**Scraping logic**).

### Phase 5

Stitch everything together with an execution script (**Cron / Scheduler logic**).