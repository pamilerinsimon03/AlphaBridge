"""
Intelligence Engine — LLM-powered opportunity evaluation.

Key features:
- Uses the new google-genai SDK (google.generativeai is deprecated)
- Gemini client initialized ONCE (lazy singleton), not per-call
- Adaptive rate limiting: starts fast, slows down only after 429s
- Robust JSON parsing with fallback regex extraction
- Proper error classification (rate limit vs. content error vs. network)
- Configurable batch size to stay within free-tier quotas
- spaCy priority scoring with graceful degradation
- **Web Search Integration:**
  - Gemini Grounding (Google Search) for high-priority items
  - DuckDuckGo pre-enrichment for low-priority / fallback
  - Auto-rejection of confirmed scams via web evidence
"""

import json
import random
import re
import time

from google import genai
from google.genai import types

from src.config import (
    EVAL_BATCH_SIZE,
    EVAL_INITIAL_DELAY,
    EVAL_JSON_MAX_RETRIES,
    EVAL_MAX_CONTENT_CHARS,
    EVAL_RATE_LIMIT_DELAY,
    EVAL_RATE_LIMIT_COOLDOWN,
    GEMINI_API_KEY,
    GEMINI_PRIMARY_MODEL,
    GEMINI_PREMIUM_MODEL,
    GEMINI_GROUNDING_ENABLED,
    WEB_SEARCH_ENABLED,
)
from src.database import get_connection
from src.logger import get_logger

log = get_logger("intelligence")

# ── spaCy (optional, graceful degradation) ─────────────────────────────
_nlp = None
try:
    import spacy
    _nlp = spacy.load("en_core_web_sm")
    log.debug("spaCy model loaded successfully.")
except Exception:
    log.warning("spaCy model not available — NLP priority scoring disabled.")


# ── System prompt ──────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are an expert OSINT analyst for a Nigerian user seeking high-quality, \
early-stage online opportunities.
Your job is to act as a RUTHLESS GATEKEEPER.  Reject any "fluff".

Fluff: user questions/complaints, people offering their own generic services, \
saturated/low-pay tasks.
Actionable Opportunity: a clearly defined task, job, bounty, or program the \
user can apply for or participate in to earn money.

Return a JSON object with EXACTLY this schema (no extra keys):
{
  "Is_Actionable": true/false,
  "Rejection_Reason": "string or empty",
  "Opportunity_Type": "string",
  "Expected_Payout": "string",
  "Category": "string",
  "Geo_Viability": true/false,
  "Scam_Probability": integer 1-10,
  "Lucrative_Score": integer 1-10,
  "Executive_Summary": "string (max 2 sentences)",
  "Verification_Status": "Verified" or "Unverified" or "Suspicious",
  "Web_Sources": ["url1", "url2"] or []
}

Rules:
- Is_Actionable = True ONLY for real, open opportunities.
- Geo_Viability = False if US/EU residency or SSN is required.
- Scam_Probability: high for MLMs or upfront fees.
- Lucrative_Score: MUST penalize saturated tasks (data entry → max 3).  \
  8-10 reserved for high-barrier, early-adoption, or highly profitable niches.
- Executive_Summary: exactly what clicking the link lets the user do to earn.
- Verification_Status: set to "Verified" if web evidence confirms the \
  opportunity is legitimate, "Suspicious" if scam reports or fraud warnings \
  are found, "Unverified" if no web evidence is available.
- Web_Sources: list of URLs used to verify (empty if no web search was done).
- CRITICAL: If web search reveals this is a KNOWN SCAM, set Scam_Probability \
  to 10 regardless of other factors.

When web search results or grounding data are available, use them to:
1. Verify if the platform/opportunity actually exists and is legitimate.
2. Check for known scam reports or fraud warnings.
3. Confirm geo-viability claims (especially Nigeria/Global access).
4. Assess current payout rates vs. claimed rates.
5. Cite your sources in Web_Sources when using web data.
"""


# ── Lazy singleton client ──────────────────────────────────────────────

_client: genai.Client | None = None


def _get_client() -> genai.Client:
    """Return a cached Gemini client instance."""
    global _client
    if _client is None:
        _client = genai.Client(api_key=GEMINI_API_KEY)
        log.debug("Initialized Gemini client.")
    return _client


# ── Priority scoring ──────────────────────────────────────────────────

_HIGH_SIGNAL_KEYWORDS = frozenset([
    "bounty", "beta", "reward", "airdrop", "hire", "hiring",
    "pay", "earned", "grants", "testnet", "remote", "freelance",
    "contract", "token", "nft", "web3",
])


def calculate_priority(raw_content: str, mention_count: int) -> str:
    """Classify an opportunity as 'High' or 'Low' priority using heuristics + NLP."""
    if mention_count > 1:
        return "High"

    score = 0
    content_lower = raw_content.lower()

    for kw in _HIGH_SIGNAL_KEYWORDS:
        if kw in content_lower:
            score += 1

    if _nlp and len(raw_content) > 20:
        doc = _nlp(raw_content[:2500])
        if any(ent.label_ == "MONEY" for ent in doc.ents):
            score += 2
        if any(ent.label_ == "ORG" for ent in doc.ents):
            score += 1

    return "High" if score >= 2 else "Low"


# ── JSON parsing with fallback ────────────────────────────────────────

def _parse_llm_json(text: str) -> dict | None:
    """
    Try to parse JSON from LLM output, handling common failure modes
    like markdown code fences wrapping the JSON.
    """
    text = text.strip()

    # Attempt 1: direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Attempt 2: extract from markdown code fence
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # Attempt 3: find first { ... } block
    match = re.search(r"\{[^{}]*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return None


# ── Single-opportunity evaluation ─────────────────────────────────────

def _evaluate_one(
    model_name: str,
    raw_content: str,
    use_grounding: bool = False,
) -> dict | None:
    """
    Send raw_content to Gemini and return the parsed evaluation dict.

    Parameters
    ----------
    model_name : str
        Gemini model to use.
    raw_content : str
        The opportunity's raw scraped text.
    use_grounding : bool
        If True, attach Google Search tool so the model can search
        the web autonomously during evaluation.
    """
    client = _get_client()

    # Truncate to stay within free-tier token limits
    truncated = raw_content[:EVAL_MAX_CONTENT_CHARS]

    # Build tools list for Gemini Grounding
    tools = None
    if use_grounding and GEMINI_GROUNDING_ENABLED:
        tools = [types.Tool(google_search=types.GoogleSearch())]

    # If not grounding, try DDG pre-enrichment
    search_context = ""
    if not use_grounding and WEB_SEARCH_ENABLED:
        try:
            from src.web_search import research_opportunity
            search_context = research_opportunity(truncated)
        except Exception as exc:
            log.debug("DDG enrichment failed: %s", exc)

    # Build prompt with optional search context
    prompt = "Evaluate this content and return the JSON evaluation:\n\n"
    prompt += truncated
    if search_context:
        prompt += f"\n\n--- WEB RESEARCH CONTEXT ---\n{search_context}"

    config_kwargs = {
        "system_instruction": SYSTEM_PROMPT,
    }
    # Gemini rejects response_mime_type="application/json" when tools
    # are attached.  When grounding is active we rely on _parse_llm_json()
    # to extract the JSON from the free-text response instead.
    if not tools:
        config_kwargs["response_mime_type"] = "application/json"
    if tools:
        config_kwargs["tools"] = tools

    for attempt in range(EVAL_JSON_MAX_RETRIES + 1):
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )

        result = _parse_llm_json(response.text)
        if result is not None:
            # Extract grounding sources from response metadata
            if use_grounding:
                grounding_sources = _extract_grounding_sources(response)
                if grounding_sources:
                    existing = result.get("Web_Sources", [])
                    if isinstance(existing, list):
                        result["Web_Sources"] = list(
                            set(existing + grounding_sources)
                        )
                    else:
                        result["Web_Sources"] = grounding_sources

            # Auto-reject confirmed scams
            _enforce_scam_rejection(result)

            return result

        log.warning(
            "Malformed JSON from %s (attempt %d) — raw: %.200s",
            model_name, attempt + 1, response.text,
        )

    return None


def _extract_grounding_sources(response) -> list[str]:
    """Extract source URLs from Gemini's grounding metadata."""
    sources = []
    try:
        if hasattr(response, "candidates") and response.candidates:
            candidate = response.candidates[0]
            gm = getattr(candidate, "grounding_metadata", None)
            if gm and hasattr(gm, "grounding_chunks"):
                for chunk in (gm.grounding_chunks or []):
                    if hasattr(chunk, "web") and chunk.web:
                        uri = getattr(chunk.web, "uri", None)
                        if uri:
                            sources.append(uri)
    except Exception as exc:
        log.debug("Could not extract grounding sources: %s", exc)
    return sources


def _enforce_scam_rejection(evaluation: dict) -> None:
    """
    If web evidence flags the opportunity as suspicious,
    auto-reject by setting Scam_Probability to 10.
    """
    status = evaluation.get("Verification_Status", "Unverified")
    if status == "Suspicious":
        evaluation["Scam_Probability"] = 10
        evaluation["Is_Actionable"] = False
        if not evaluation.get("Rejection_Reason"):
            evaluation["Rejection_Reason"] = "Flagged as scam via web verification"
        log.info("Auto-rejected: web verification flagged as Suspicious.")


# ── Rate limit error detection ────────────────────────────────────────

def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in ("429", "resourceexhausted", "rate limit", "quota"))


# ── Main processing loop ─────────────────────────────────────────────

def process_fresh_opportunities() -> None:
    """
    Fetch 'Fresh' items, classify priority, evaluate via Gemini,
    and update the database.
    """
    from src.config import require_gemini
    require_gemini()

    with get_connection() as conn:
        c = conn.cursor()

        c.execute(
            "SELECT * FROM opportunities WHERE Status = 'Fresh' "
            "ORDER BY First_Seen_Date ASC LIMIT ?",
            (EVAL_BATCH_SIZE,),
        )
        rows = c.fetchall()

        if not rows:
            log.info("No Fresh opportunities to evaluate.")
            return

        # ── Classify priority ──
        high, low = [], []
        for row in rows:
            prio = calculate_priority(row["Raw_Content"], row["Mention_Count"])
            (high if prio == "High" else low).append(row)

        log.info(
            "Evaluating %d items (%d High, %d Low priority).",
            len(rows), len(high), len(low),
        )

        # Strategy: high-priority → premium model (2.5-flash),
        #           low-priority  → primary model (2.0-flash, generous quota).
        # If the premium model rate-limits, fall back to primary with a cooldown.
        current_delay = EVAL_INITIAL_DELAY
        using_fallback = False
        quota_exhausted = False

        def _save_evaluation(opp_id: int, evaluation: dict) -> None:
            """Write evaluation results to the DB."""
            # Serialize Web_Sources list to JSON string for storage
            web_sources_raw = evaluation.get("Web_Sources", [])
            if isinstance(web_sources_raw, list):
                import json as _json
                web_sources_str = _json.dumps(web_sources_raw)
            else:
                web_sources_str = str(web_sources_raw)

            c.execute(
                """
                UPDATE opportunities
                SET Status              = 'Evaluated',
                    Is_Actionable       = ?,
                    Rejection_Reason    = ?,
                    Opportunity_Type    = ?,
                    Expected_Payout     = ?,
                    Category            = ?,
                    Geo_Viability       = ?,
                    Scam_Probability    = ?,
                    Lucrative_Score     = ?,
                    Executive_Summary   = ?,
                    Web_Sources         = ?,
                    Verification_Status = ?
                WHERE Opportunity_ID = ?
                """,
                (
                    evaluation.get("Is_Actionable", False),
                    evaluation.get("Rejection_Reason", ""),
                    evaluation.get("Opportunity_Type", "Unknown"),
                    evaluation.get("Expected_Payout", "Unknown"),
                    evaluation.get("Category", "Unknown"),
                    evaluation.get("Geo_Viability", False),
                    evaluation.get("Scam_Probability", 10),
                    evaluation.get("Lucrative_Score", 1),
                    evaluation.get("Executive_Summary", ""),
                    web_sources_str,
                    evaluation.get("Verification_Status", "Unverified"),
                    opp_id,
                ),
            )
            conn.commit()

        def _process_batch(
            batch: list,
            model_name: str,
            grounding_enabled: bool = False,
        ) -> None:
            nonlocal using_fallback, quota_exhausted, current_delay

            for row in batch:
                if quota_exhausted:
                    return

                opp_id = row["Opportunity_ID"]

                # Guard: skip if status changed between fetch and now
                check = c.execute(
                    "SELECT Status FROM opportunities WHERE Opportunity_ID = ?",
                    (opp_id,),
                ).fetchone()
                if check and check["Status"] != "Fresh":
                    log.debug("Skipping #%d — status already %s.", opp_id, check["Status"])
                    continue

                active_model = GEMINI_PRIMARY_MODEL if using_fallback else model_name
                use_grounding = grounding_enabled and not using_fallback
                log.info(
                    "Evaluating #%d with %s%s…",
                    opp_id, active_model,
                    " + Grounding" if use_grounding else "",
                )

                try:
                    evaluation = _evaluate_one(
                        active_model,
                        row["Raw_Content"],
                        use_grounding=use_grounding,
                    )

                    if evaluation is None:
                        log.warning("Failed to parse evaluation for #%d — skipping.", opp_id)
                        continue

                    _save_evaluation(opp_id, evaluation)
                    log.info(
                        "✓ Evaluated #%d — Actionable=%s, Score=%s, Verified=%s",
                        opp_id,
                        evaluation.get("Is_Actionable"),
                        evaluation.get("Lucrative_Score"),
                        evaluation.get("Verification_Status", "Unverified"),
                    )

                    # Adaptive delay + jitter
                    jitter = random.uniform(0, 0.5)
                    time.sleep(current_delay + jitter)

                except Exception as exc:
                    if _is_rate_limit_error(exc):
                        if not using_fallback:
                            log.warning(
                                "Rate limit hit on %s — cooling down %.0fs before falling back to %s.",
                                active_model, EVAL_RATE_LIMIT_COOLDOWN, GEMINI_PRIMARY_MODEL,
                            )
                            using_fallback = True
                            current_delay = EVAL_RATE_LIMIT_DELAY

                            # Cooldown before hitting the fallback model
                            time.sleep(EVAL_RATE_LIMIT_COOLDOWN)

                            # Retry this item with fallback
                            try:
                                evaluation = _evaluate_one(
                                    GEMINI_PRIMARY_MODEL, row["Raw_Content"]
                                )
                                if evaluation:
                                    _save_evaluation(opp_id, evaluation)
                            except Exception as fallback_exc:
                                if _is_rate_limit_error(fallback_exc):
                                    log.error(
                                        "Primary model also rate-limited. "
                                        "Quota exhausted — stopping evaluation."
                                    )
                                    quota_exhausted = True
                                else:
                                    log.error("Fallback error on #%d: %s", opp_id, fallback_exc)
                        else:
                            log.warning(
                                "Rate limit on primary model — waiting %.0fs before retrying.",
                                EVAL_RATE_LIMIT_COOLDOWN,
                            )
                            time.sleep(EVAL_RATE_LIMIT_COOLDOWN)
                            # One more try after cooldown
                            try:
                                evaluation = _evaluate_one(
                                    GEMINI_PRIMARY_MODEL, row["Raw_Content"]
                                )
                                if evaluation:
                                    _save_evaluation(opp_id, evaluation)
                            except Exception:
                                log.error("Quota exhausted after cooldown — stopping.")
                                quota_exhausted = True
                    else:
                        log.error("Non-rate-limit error on #%d: %s", opp_id, exc)

        # High priority → premium model + Gemini Grounding (Google Search)
        _process_batch(high, GEMINI_PREMIUM_MODEL, grounding_enabled=True)

        # Low priority → primary model + DDG pre-enrichment (no grounding)
        if not quota_exhausted:
            _process_batch(low, GEMINI_PRIMARY_MODEL, grounding_enabled=False)

    log.info("═══ Intelligence Engine run complete. ═══")


if __name__ == "__main__":
    process_fresh_opportunities()
