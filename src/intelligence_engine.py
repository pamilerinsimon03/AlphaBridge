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
from dataclasses import dataclass
from datetime import datetime, timezone

from google import genai
from google.genai import types

from src.config import (
    EVAL_BATCH_SIZE,
    EVAL_BACKLOG_SCAN_LIMIT,
    EVAL_EXTERNAL_PROVIDER_CHAIN,
    EVAL_GROUNDING_MIN_TRIAGE_SCORE,
    EVAL_INITIAL_DELAY,
    EVAL_JSON_MAX_RETRIES,
    EVAL_LLM_MIN_TRIAGE_SCORE,
    EVAL_MAX_CONTENT_CHARS,
    EVAL_MODEL_CHAIN,
    EVAL_RATE_LIMIT_DELAY,
    EVAL_RATE_LIMIT_COOLDOWN,
    EVAL_RULE_REJECT_LIMIT,
    GEMINI_API_KEY,
    GEMINI_GROUNDING_ENABLED,
    GROQ_API_KEY,
    GROQ_BASE_URL,
    GROQ_MODEL,
    OPENROUTER_API_KEY,
    OPENROUTER_BASE_URL,
    OPENROUTER_MODEL,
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

IMPORTANT: You MUST return ONLY a valid JSON object enclosed in { }. Do not return yaml or plain text. Every key must be enclosed in double quotes.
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
- Do not set Is_Actionable=False just because the opportunity is unverified.
  Use Verification_Status and Scam_Probability for that.
- Set Is_Actionable=False when there is no clear action path, no current
  application/contact/link, the post is just news/advice/chatter, the user is
  selling their own services, the offer is already closed, or the user must pay
  upfront.
- Geo_Viability = False if US/EU residency or SSN is required.
- Geo_Viability = True if the post says remote/worldwide/global or has no
  explicit Nigeria-blocking requirement.
- Scam_Probability: high for MLMs or upfront fees.
- Lucrative_Score must be internally consistent:
  * 1-3 = low-value, saturated, vague, or likely not worth acting on.
  * 4-6 = modest but real earning opportunity.
  * 7-10 = strong upside, early-stage, scarce, high pay, bounty, grant,
    airdrop/testnet with credible backing, or high time-to-reward.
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

def _parse_llm_json(text: str | None) -> dict | None:
    """
    Try to parse JSON from LLM output, handling common failure modes
    like markdown code fences wrapping the JSON.
    """
    if not text:
        return None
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

    # Attempt 4: try parsing YAML if it output a plain yaml block instead of JSON
    try:
        import yaml
        parsed = yaml.safe_load(text)
        if isinstance(parsed, dict) and "Is_Actionable" in parsed:
            return parsed
    except Exception:
        pass

    # Attempt 5: try wrapping in braces to make it valid YAML/JSON
    if ":" in text and not text.startswith("{"):
        try:
            import yaml
            parsed = yaml.safe_load("{" + text + "}")
            if isinstance(parsed, dict) and "Is_Actionable" in parsed:
                return parsed
        except Exception:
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

    prompt = _build_prompt(truncated, search_context)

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


@dataclass(frozen=True)
class TriageDecision:
    """Local, zero-cost decision made before spending LLM quota."""

    score: int
    reason: str
    should_use_llm: bool
    use_grounding: bool = False
    evaluation: dict | None = None


_ACTION_TERMS = frozenset([
    "apply", "application", "hiring", "hire", "paid", "pay", "payout",
    "reward", "bounty", "grant", "stipend", "contract", "freelance",
    "remote", "beta", "tester", "testing", "testnet", "airdrop",
    "campaign", "program", "open role", "job", "earn", "usdt", "usd",
])

_STRONG_ALPHA_TERMS = frozenset([
    "bounty", "bug bounty", "beta tester", "paid beta", "testnet",
    "airdrop", "grant", "early access", "ambassador", "research study",
    "ai training", "data annotation", "user testing", "qa tester",
])

_LOW_SIGNAL_SOURCES = frozenset([
    "Hacker News",
    "The Hacker News",
    "DataHoarder",
    "SignalIdentification",
])

_HIGH_SIGNAL_SOURCES = frozenset([
    "Remote Jobs",
    "Remote Web3, AI, Crypto & Blockchain Jobs",
    "Work in Startups - Remote",
    "Airdrop For All",
    "AirdropAlert-com",
    "Hacker101 Discord",
])

_PERSONAL_OR_CHATTER_PATTERNS = [
    r"\blooking for referrals\b",
    r"\blooking for (a )?(job|work|role|advice)\b",
    r"\bhow do i\b",
    r"\bhow can i\b",
    r"\banyone (know|worked|tried|using)\b",
    r"\bis there any\b",
    r"\bneed advice\b",
    r"\bfor hire\b",
    r"\bavailable right now for any online work\b",
    r"\bmy resume\b",
]

_INFO_ARTICLE_PATTERNS = [
    r"\bbest ways\b",
    r"\bguide to\b",
    r"\bwhat is\b",
    r"\bhow to\b",
    r"\bcase study\b",
    r"\bnews\b",
    r"\breview\b",
    r"\bpodcast\b",
    r"\byoutube\b",
]

_SCAM_PATTERNS = [
    r"\bupfront fee\b",
    r"\bregistration fee\b",
    r"\btraining kit\b",
    r"\bpay .* to (start|join|unlock|activate)\b",
    r"\bguaranteed\b.*\b(\$|usd|profit|daily|per day)\b",
    r"\bdouble your money\b",
    r"\bmlm\b",
    r"\bponzi\b",
]

_GEO_BLOCK_PATTERNS = [
    r"\bus residents? only\b",
    r"\bmust be (in|located in|based in) (the )?u\.?s\.?\b",
    r"\bssn\b",
    r"\beu residents? only\b",
    r"\buk residents? only\b",
]


def _matches_any(patterns: list[str], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        if value.endswith("Z"):
            value = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def _age_days(row) -> int:
    first_seen = _parse_datetime(row["First_Seen_Date"])
    if first_seen is None:
        return 0
    return max(0, (datetime.now(timezone.utc) - first_seen).days)


def _clamp_int(value, default: int = 1, minimum: int = 0, maximum: int = 10) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return False


def _rule_evaluation(
    *,
    reason: str,
    category: str,
    scam_probability: int = 2,
    lucrative_score: int = 1,
    geo_viability: bool = True,
    verification_status: str = "Unverified",
) -> dict:
    return {
        "Is_Actionable": False,
        "Rejection_Reason": reason,
        "Opportunity_Type": "Not an opportunity",
        "Expected_Payout": "Unknown",
        "Category": category,
        "Geo_Viability": geo_viability,
        "Scam_Probability": scam_probability,
        "Lucrative_Score": lucrative_score,
        "Executive_Summary": reason,
        "Verification_Status": verification_status,
        "Web_Sources": [],
    }


def _normalize_evaluation(evaluation: dict) -> dict:
    """Coerce model/provider output into the DB schema and fix contradictions."""
    normalized = {
        "Is_Actionable": _as_bool(evaluation.get("Is_Actionable", False)),
        "Rejection_Reason": str(evaluation.get("Rejection_Reason") or ""),
        "Opportunity_Type": str(evaluation.get("Opportunity_Type") or "Unknown"),
        "Expected_Payout": str(evaluation.get("Expected_Payout") or "Unknown"),
        "Category": str(evaluation.get("Category") or "Unknown"),
        "Geo_Viability": _as_bool(evaluation.get("Geo_Viability", False)),
        "Scam_Probability": _clamp_int(
            evaluation.get("Scam_Probability"), default=10, minimum=1
        ),
        "Lucrative_Score": _clamp_int(
            evaluation.get("Lucrative_Score"), default=1, minimum=0
        ),
        "Executive_Summary": str(evaluation.get("Executive_Summary") or ""),
        "Verification_Status": str(
            evaluation.get("Verification_Status") or "Unverified"
        ),
        "Web_Sources": evaluation.get("Web_Sources", []),
    }

    if normalized["Verification_Status"] not in {
        "Verified",
        "Unverified",
        "Suspicious",
    }:
        normalized["Verification_Status"] = "Unverified"

    if not isinstance(normalized["Web_Sources"], list):
        normalized["Web_Sources"] = []

    _enforce_scam_rejection(normalized)

    if not normalized["Is_Actionable"]:
        normalized["Lucrative_Score"] = min(normalized["Lucrative_Score"], 3)
        if not normalized["Rejection_Reason"]:
            normalized["Rejection_Reason"] = "No clear current earning action path."

    if normalized["Scam_Probability"] >= 7:
        normalized["Is_Actionable"] = False
        normalized["Lucrative_Score"] = min(normalized["Lucrative_Score"], 2)
        if not normalized["Rejection_Reason"]:
            normalized["Rejection_Reason"] = "High scam probability."

    return normalized


def triage_opportunity(row) -> TriageDecision:
    """
    Score a Fresh row before LLM evaluation.

    This protects rate limits by rejecting obvious noise locally and ranking the
    remaining backlog by alpha potential instead of oldest-first order.
    """
    raw_content = row["Raw_Content"] or ""
    text = raw_content.lower()
    signal_text = re.sub(r"https?://\S+|www\.\S+", " ", text)
    source = row["Source_Name"] or ""
    mention_count = row["Mention_Count"] or 1
    age_days = _age_days(row)

    if _matches_any(_SCAM_PATTERNS, text):
        return TriageDecision(
            score=0,
            reason="upfront fee or unrealistic guaranteed-payout markers",
            should_use_llm=False,
            evaluation=_rule_evaluation(
                reason="Rejected by local triage: upfront fee or guaranteed payout scam markers.",
                category="Scam",
                scam_probability=10,
                lucrative_score=1,
                geo_viability=False,
                verification_status="Suspicious",
            ),
        )

    if _matches_any(_GEO_BLOCK_PATTERNS, text):
        return TriageDecision(
            score=1,
            reason="explicit geography or SSN restriction",
            should_use_llm=False,
            evaluation=_rule_evaluation(
                reason="Rejected by local triage: explicitly blocks non-US/EU users or requires SSN/residency.",
                category="Geo-blocked",
                scam_probability=2,
                lucrative_score=1,
                geo_viability=False,
            ),
        )

    score = 0
    if source in _HIGH_SIGNAL_SOURCES:
        score += 2
    if source in _LOW_SIGNAL_SOURCES:
        score -= 2
    if row["Original_URL"]:
        score += 1
    if mention_count > 1:
        score += min(3, mention_count - 1)
    if re.search(
        r"(\$|usd|usdt|ngn|gbp|eur)\s?\d|\d+\s?(usd|usdt|ngn|/hr|per hour)",
        signal_text,
    ):
        score += 2
    if any(term in signal_text for term in _ACTION_TERMS):
        score += 2
    if any(term in signal_text for term in _STRONG_ALPHA_TERMS):
        score += 3
    if any(term in signal_text for term in ("worldwide", "global", "remote", "nigeria")):
        score += 1
    if _matches_any(_PERSONAL_OR_CHATTER_PATTERNS, signal_text):
        score -= 4
    if _matches_any(_INFO_ARTICLE_PATTERNS, signal_text):
        score -= 3
    if age_days > 14:
        score -= 2
    elif age_days <= 3:
        score += 1

    if score < EVAL_LLM_MIN_TRIAGE_SCORE:
        stale_note = " stale" if age_days > 14 else ""
        return TriageDecision(
            score=score,
            reason=f"low-signal{stale_note} content",
            should_use_llm=False,
            evaluation=_rule_evaluation(
                reason="Rejected by local triage: no clear, current earning opportunity signal.",
                category="Noise",
                scam_probability=2,
                lucrative_score=max(0, min(3, score)),
                geo_viability=True,
            ),
        )

    use_grounding = score >= EVAL_GROUNDING_MIN_TRIAGE_SCORE
    return TriageDecision(
        score=score,
        reason="plausible earning opportunity",
        should_use_llm=True,
        use_grounding=use_grounding,
    )


def _build_prompt(raw_content: str, search_context: str = "") -> str:
    prompt = "Evaluate this content and return the JSON evaluation:\n\n"
    prompt += raw_content[:EVAL_MAX_CONTENT_CHARS]
    if search_context:
        prompt += f"\n\n--- WEB RESEARCH CONTEXT ---\n{search_context}"
    return prompt


def _save_evaluation(conn, opp_id: int, evaluation: dict) -> None:
    """Write normalized evaluation results to the DB."""
    web_sources_raw = evaluation.get("Web_Sources", [])
    if isinstance(web_sources_raw, list):
        web_sources_str = json.dumps(web_sources_raw)
    else:
        web_sources_str = str(web_sources_raw)

    conn.execute(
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
            Verification_Status = ?,
            Evaluated_Date      = ?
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
            datetime.now(timezone.utc).isoformat(),
            opp_id,
        ),
    )
    conn.commit()


def _rate_limit_wait_seconds(exc: Exception, default: float) -> float:
    msg = str(exc)
    patterns = [
        r"retryDelay['\"]?:\s*['\"]?(\d+(?:\.\d+)?)s",
        r"retry[_ ]?after['\"]?:\s*['\"]?(\d+(?:\.\d+)?)",
        r"seconds:\s*(\d+(?:\.\d+)?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, msg, re.IGNORECASE)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
    return default


def _external_provider_configs() -> dict[str, dict[str, str]]:
    return {
        "groq": {
            "api_key": GROQ_API_KEY,
            "base_url": GROQ_BASE_URL,
            "model": GROQ_MODEL,
        },
        "openrouter": {
            "api_key": OPENROUTER_API_KEY,
            "base_url": OPENROUTER_BASE_URL,
            "model": OPENROUTER_MODEL,
        },
    }


def _evaluate_openai_compatible(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    raw_content: str,
) -> dict | None:
    """Evaluate via an OpenAI-compatible chat/completions provider."""
    import requests

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/alphabridge"
        headers["X-Title"] = "AlphaBridge"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_prompt(raw_content)},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }

    response = requests.post(url, headers=headers, json=payload, timeout=60)
    if response.status_code == 429:
        raise RuntimeError(f"{provider} 429 rate limit: {response.text[:300]}")
    response.raise_for_status()
    data = response.json()
    text = data["choices"][0]["message"]["content"]
    result = _parse_llm_json(text)
    if result is None:
        return None
    return _normalize_evaluation(result)


def _evaluate_with_fallbacks(
    raw_content: str,
    *,
    use_grounding: bool,
    rate_limited_until: dict[str, float],
) -> tuple[dict | None, str | None, bool]:
    """
    Try Gemini model chain, then optional external providers.

    Returns (evaluation, provider_label, any_attempted).
    """
    now = time.monotonic()
    any_attempted = False

    if GEMINI_API_KEY:
        for model_name in EVAL_MODEL_CHAIN:
            model_key = f"gemini:{model_name}"
            if rate_limited_until.get(model_key, 0) > now:
                continue

            grounding_modes = [use_grounding, False] if use_grounding else [False]
            for grounded in dict.fromkeys(grounding_modes):
                any_attempted = True
                try:
                    evaluation = _evaluate_one(
                        model_name,
                        raw_content,
                        use_grounding=grounded,
                    )
                    if evaluation is not None:
                        label = f"{model_name}{' + Grounding' if grounded else ''}"
                        return _normalize_evaluation(evaluation), label, False
                    log.warning("Malformed evaluation from %s.", model_name)
                except Exception as exc:
                    if _is_rate_limit_error(exc):
                        wait = _rate_limit_wait_seconds(
                            exc,
                            EVAL_RATE_LIMIT_COOLDOWN,
                        )
                        rate_limited_until[model_key] = time.monotonic() + wait
                        log.warning(
                            "Rate limit on %s%s - cooling %.0fs and trying next fallback.",
                            model_name,
                            " + Grounding" if grounded else "",
                            wait,
                        )
                        time.sleep(min(wait, EVAL_RATE_LIMIT_DELAY))
                        break
                    log.error("Model error on %s: %s", model_name, exc)
                    break

    provider_configs = _external_provider_configs()
    for provider in EVAL_EXTERNAL_PROVIDER_CHAIN:
        config = provider_configs.get(provider)
        if not config or not config["api_key"]:
            continue

        provider_key = f"{provider}:{config['model']}"
        if rate_limited_until.get(provider_key, 0) > now:
            continue

        any_attempted = True
        try:
            evaluation = _evaluate_openai_compatible(
                provider,
                config["base_url"],
                config["api_key"],
                config["model"],
                raw_content,
            )
            if evaluation is not None:
                return evaluation, f"{provider}:{config['model']}", False
        except Exception as exc:
            if _is_rate_limit_error(exc):
                wait = _rate_limit_wait_seconds(exc, EVAL_RATE_LIMIT_COOLDOWN)
                rate_limited_until[provider_key] = time.monotonic() + wait
                log.warning(
                    "Rate limit on %s - cooling %.0fs and trying next fallback.",
                    provider_key,
                    wait,
                )
                time.sleep(min(wait, EVAL_RATE_LIMIT_DELAY))
            else:
                log.error("Provider error on %s: %s", provider_key, exc)

    return None, None, any_attempted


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

    log.info("=== Intelligence Engine run complete. ===")


def process_fresh_opportunities() -> None:
    """
    Triage Fresh items, evaluate plausible leads, and update the database.

    This definition intentionally supersedes the original oldest-first loop
    above. Keeping the replacement here avoids a large noisy diff in the
    surrounding legacy function while changing the imported runtime behavior.
    """
    if not (GEMINI_API_KEY or GROQ_API_KEY or OPENROUTER_API_KEY):
        from src.config import require_gemini
        require_gemini()

    with get_connection() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT * FROM opportunities WHERE Status = 'Fresh' "
            "ORDER BY First_Seen_Date DESC LIMIT ?",
            (EVAL_BACKLOG_SCAN_LIMIT,),
        )
        rows = c.fetchall()

        if not rows:
            log.info("No Fresh opportunities to evaluate.")
            return

        decisions: list[tuple[object, TriageDecision]] = [
            (row, triage_opportunity(row)) for row in rows
        ]
        auto_rejects = [
            item for item in decisions
            if not item[1].should_use_llm and item[1].evaluation is not None
        ]
        auto_rejects.sort(key=lambda item: item[0]["First_Seen_Date"] or "")
        auto_rejects = auto_rejects[:EVAL_RULE_REJECT_LIMIT]
        llm_candidates = [
            item for item in decisions
            if item[1].should_use_llm
        ]
        llm_candidates.sort(
            key=lambda item: (
                item[1].score,
                item[0]["Mention_Count"] or 1,
                item[0]["First_Seen_Date"] or "",
            ),
            reverse=True,
        )
        selected = llm_candidates[:EVAL_BATCH_SIZE]

        log.info(
            "Triage scanned %d Fresh rows: %d local rejects, %d LLM candidates, %d selected.",
            len(rows),
            len(auto_rejects),
            len(llm_candidates),
            len(selected),
        )

        for row, decision in auto_rejects:
            opp_id = row["Opportunity_ID"]
            check = c.execute(
                "SELECT Status FROM opportunities WHERE Opportunity_ID = ?",
                (opp_id,),
            ).fetchone()
            if check and check["Status"] != "Fresh":
                continue
            _save_evaluation(
                conn,
                opp_id,
                _normalize_evaluation(decision.evaluation or {}),
            )

        if auto_rejects:
            log.info(
                "Local triage evaluated/rejected %d obvious noise rows.",
                len(auto_rejects),
            )

        rate_limited_until: dict[str, float] = {}
        evaluated_with_llm = 0
        deferred = 0

        for row, decision in selected:
            opp_id = row["Opportunity_ID"]
            check = c.execute(
                "SELECT Status FROM opportunities WHERE Opportunity_ID = ?",
                (opp_id,),
            ).fetchone()
            if check and check["Status"] != "Fresh":
                log.debug("Skipping #%d - status already %s.", opp_id, check["Status"])
                continue

            log.info(
                "Evaluating #%d (triage=%d, grounding=%s).",
                opp_id,
                decision.score,
                "yes" if decision.use_grounding else "no",
            )

            evaluation, provider_label, attempted = _evaluate_with_fallbacks(
                row["Raw_Content"],
                use_grounding=decision.use_grounding,
                rate_limited_until=rate_limited_until,
            )

            if evaluation is None:
                deferred += 1
                if attempted:
                    log.warning(
                        "Deferred #%d - configured LLM fallbacks failed or are cooling down.",
                        opp_id,
                    )
                else:
                    log.warning("No LLM provider configured for #%d.", opp_id)
                continue

            _save_evaluation(conn, opp_id, evaluation)
            evaluated_with_llm += 1
            log.info(
                "Evaluated #%d via %s - Actionable=%s, Score=%s, Verified=%s",
                opp_id,
                provider_label,
                evaluation.get("Is_Actionable"),
                evaluation.get("Lucrative_Score"),
                evaluation.get("Verification_Status", "Unverified"),
            )

            jitter = random.uniform(0, 0.5)
            time.sleep(EVAL_INITIAL_DELAY + jitter)

        if deferred:
            log.warning("%d selected candidates remain Fresh for a later run.", deferred)

        log.info(
            "Evaluation summary: %d local, %d LLM, %d deferred.",
            len(auto_rejects),
            evaluated_with_llm,
            deferred,
        )

    log.info("=== Intelligence Engine run complete. ===")


if __name__ == "__main__":
    process_fresh_opportunities()
