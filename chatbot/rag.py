"""
Gemini-powered Retrieval Augmented Generation (RAG) engine.

Design goals:
- Train on whatever local data is available: knowledge entries from Supabase
  (portal_bot_knowledge) plus any PDF/TXT files dropped into chatbot/data/.
- Produce accurate, grounded answers using Gemini, with a graceful fallback
  to a support email when the knowledge base has no relevant information.
- Work cross-platform with minimal dependencies (uses numpy cosine similarity
  instead of FAISS to avoid Windows build issues); the module still exposes a
  FAISS-style ingest / ask interface.

Public API
----------
- `is_configured()`                          -> bool
- `invalidate_cache()`                       -> None
- `ingest_knowledge_entries(entries)`        -> int (number of chunks indexed)
- `ingest_file(path)`                        -> int (number of chunks added)
- `answer_question(question, knowledge_entries, support_email=None, top_k=4)`
    -> dict with keys: ok, answer, is_fallback, score, matches, support_email
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)


# ─── Configuration ────────────────────────────────────────────────────────────

_MODULE_DIR = Path(__file__).resolve().parent
_CACHE_DIR = _MODULE_DIR / "cache"
_DATA_DIR = _MODULE_DIR / "data"
_INDEX_PATH = _CACHE_DIR / "index.json"

_EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
# Gemini is the *secondary* generation backend (Groq is primary). The free
# tier on this project's key has no gemini-2.5-pro / 2.0-flash quota, so
# 2.5-flash is the strongest model that reliably answers; gemini-flash-latest
# is a rolling alias used as the last resort.
# Override with GEMINI_GEN_MODEL / GEMINI_GEN_MODEL_FALLBACK env vars.
_GEN_MODEL = os.getenv("GEMINI_GEN_MODEL", "gemini-2.5-flash")
_GEN_MODEL_FALLBACK = os.getenv("GEMINI_GEN_MODEL_FALLBACK", "gemini-flash-latest")
# GroqCloud models — primary generation. gpt-oss-120b is the largest and
# strongest reasoning model on Groq (120B, 131k context) and produces markedly
# deeper, better-grounded legal answers than llama-3.3-70b, which stays as the
# fast fallback. NOTE: llama-3.1-70b-versatile is DECOMMISSIONED — do not use.
# qwen3.6-27b is avoided: it leaks raw <think> reasoning into message.content.
_GROQ_GEN_MODEL = os.getenv("GROQ_GEN_MODEL", "openai/gpt-oss-120b")
_GROQ_GEN_MODEL_FALLBACK = os.getenv("GROQ_GEN_MODEL_FALLBACK", "llama-3.3-70b-versatile")
# Third model in the chain. Groq meters tokens-per-minute separately per
# model, so a third option adds real headroom under bursty load rather than
# just being another thing to try after a wait.
_GROQ_GEN_MODEL_LAST_RESORT = os.getenv("GROQ_GEN_MODEL_LAST_RESORT", "llama-3.1-8b-instant")
# Groq bills a request against the daily token cap as (input + max_tokens),
# not actual usage — so an oversized max_tokens directly shrinks how many
# questions the free tier can answer per day. Answers are capped at 2200
# characters (~550 tokens) downstream, and gpt-oss needs room for reasoning on
# top of that, so 1400 is generous for the answer while roughly a third
# cheaper per request than a 2048 reservation.
_GROQ_MAX_TOKENS = int(os.getenv("GROQ_MAX_TOKENS", "1400"))
# Reasoning depth for gpt-oss models only (see _generate_with_groq).
_GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "medium")
_EMBED_DIM = int(os.getenv("GEMINI_EMBED_DIM", "768"))

# Chunking for long content.
# 1800 chars per chunk works better for dense legal text (more context per
# passage) and keeps large PDFs within the free-tier embedding quota.
_CHUNK_SIZE = 1800
_CHUNK_OVERLAP = 200
_EMBED_BATCH = 20  # Smaller batches to stay well under per-minute rate limits.

# Score thresholds on cosine similarity (0..1). Below `_MIN_SCORE` -> fallback.
_MIN_SCORE = 0.32
# The unfiltered category-safety-net is only applied when the top off-category
# result scores this high.  Raised from 0.55 → 0.65 to prevent weak, off-topic
# portal entries from blocking the keyword-search fallback for Companies Act
# questions (which score 0.55-0.63 against registration knowledge entries).
_STRONG_SCORE = 0.65
# Passages more than this far below the top match are dropped as noise,
# so Gemini only sees on-topic context.
_RELEVANT_GAP = 0.12

# Keyword-search passages scoring below this fraction of the top raw score
# are dropped as noise (see _keyword_retrieve). Keyword scores are always
# self-normalised to 1.0 at the top, so this ratio — not the absolute
# score — is what actually signals "this passage is unrelated to the top hit".
_KW_NOISE_RATIO = 0.15

# Minimum *raw* (pre-normalisation) keyword score required to take the fast
# path without confirming via vector search. Because _keyword_retrieve
# always reports the top hit as ~1.0 (self-relative normalisation), that
# normalised score cannot be used as an absolute confidence signal — a
# single weak keyword overlap looks identical to a strong exact match. This
# floor is checked against the *raw* score instead.
_KW_FAST_PATH_MIN_RAW = 12.0

# A knowledge refresh may not delete more than this fraction of the existing
# knowledge chunks in one pass — see the prune guard in _ingest_chunks.
_MAX_PRUNE_FRACTION = 0.5

# Chunk "kind" values. These decide what a refresh is allowed to delete:
#   "knowledge" — rows from the Supabase portal_bot_knowledge table. A refresh
#                 owns this set and prunes anything it no longer supplies.
#   "curated"   — entries from the JSON files in chatbot/data/. Owned by the
#                 repo, never pruned by a Supabase refresh.
#   "file"      — chunks extracted from PDFs/TXT in chatbot/data/.
_CURATED_KIND = "curated"
_KNOWLEDGE_KIND = "knowledge"

# The fast path additionally requires the runner-up to score no more than this
# fraction of the top hit. A close runner-up means keyword search found several
# lexically similar entries and cannot reliably tell which one answers the
# question, so vector search is worth its ~0.5 s.
_KW_FAST_PATH_MAX_RUNNER_UP = 0.60

# How many top curated keyword hits may be merged into vector results when
# vector search missed them (see the curated-augmentation step in
# answer_question).
_MAX_CURATED_INJECT = 2

_CACHE_DIR.mkdir(parents=True, exist_ok=True)
_DATA_DIR.mkdir(parents=True, exist_ok=True)


# ─── Topic categories (prevents retrieval leak) ───────────────────────────────
#
# Each chunk is tagged with a category at ingest time. When a user asks a
# question, we infer the question's category and filter retrieval so (for
# example) a "how do I register?" question never pulls from merger or
# debenture sections. If no category is detected (truly general question),
# retrieval is unfiltered. If the filtered retrieval is empty, we fall back
# to unfiltered so the bot never goes silent.

_CATEGORIES = (
    "registration",
    "portal",
    "offices",
    "business_names",
    "business_types",
    "merger",
    "debentures",
    "directors",
    "shares",
    "accounts",
    "constitution",
    "shareholder_rights",
    "general",
)

# Strong per-category keyword signals. Words in `strong` map that category
# with weight 3; `normal` with weight 1. Titles/tags count 3x versus body.
_CATEGORY_KEYWORDS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "registration": {
        "strong": (
            "registration", "register a company", "register company",
            "incorporation", "incorporate", "registrar",
            "certificate of incorporation", "form a company",
            "start a company", "tin", "beneficial owner",
            "track application", "check status", "application status",
            "track my application", "check my application",
            "track registration", "my application",
        ),
        "normal": (
            "application form", "registered office", "registration fee",
            "register", "registering", "applicant",
            "track", "status", "progress", "pending", "approved", "rejected",
        ),
    },
    # This portal's own features. "portal" was listed in _CATEGORIES but had no
    # keywords, so questions about the site itself ("how do I save a draft?",
    # "what does needs_edit mean?") were never routed here and fell back to
    # generic Companies Act content instead of the portal's actual behaviour.
    "portal": {
        "strong": (
            "this portal", "the portal", "this system", "this site",
            "this website", "on the portal", "online portal",
            "dashboard", "my applications", "sign up", "signup", "log in",
            "login", "account", "password", "reset password", "forgot password",
            "draft", "autosave", "auto-save", "save my progress",
            "upload", "uploaded", "upload documents", "attach",
            "application status", "track my application", "track application",
            "needs edit", "needs_edit", "returned for edit", "resubmit",
            "notification", "notifications", "chat", "message the admin",
            "invoice", "receipt", "paystack", "pay online", "payment status",
            "change of details", "annual filing", "isic", "name check",
            "form a", "certificate of registration", "download",
            "accounts unit", "approval agent", "reviewer",
        ),
        "normal": (
            "portal", "website", "site", "page", "button", "form",
            "submit", "submitted", "status", "email notification",
            "profile", "browser",
        ),
    },
    # Physical ORC offices, their contact details, and which office serves
    # which region. Region names are strong signals: a question naming a city
    # or region is almost always asking "where do I go / who do I call".
    "offices": {
        "strong": (
            "office", "offices", "orc office", "branch", "branches",
            "location", "locations", "where is", "where can i",
            # NOT a bare "address": "proof of address" and "registered address"
            # are registration/portal concepts, and matching them here filed
            # portal entries under offices, where the category penalty then
            # pushed them out of their own results.
            "office address", "postal address", "physical address",
            "nearest office", "regional office", "head office", "headquarters",
            "phone number", "telephone", "contact number",
            "opening hours", "working hours", "digital address", "ghanapost",
            "registrar of companies", "orc",
            # Cities with an office, plus regional capitals without one —
            # both mean the user is asking about physical locations.
            "accra", "kumasi", "sekondi", "takoradi", "sunyani", "tamale",
            "cape coast", "koforidua", "bolgatanga", "techiman", "goaso",
            "damongo", "nalerigu", "dambai", "sefwi wiawso",
            # Safe now that matching is word-boundary based: "wa" no longer
            # matches "was", nor "ho" the words "how"/"who".
            "wa", "ho",
            "ashanti", "greater accra", "western north", "bono east",
            "upper east", "upper west", "north east", "savannah", "oti",
            "volta", "ahafo",
        ),
        "normal": (
            "region", "regional", "visit", "in person", "walk in",
            "near me", "closest", "directions", "map", "call",
            "central", "eastern", "northern", "western", "bono",
        ),
    },
    # Registration of Business Names Act 1962 (Act 151) — trading/business
    # names, distinct from company incorporation under Act 992.
    "business_names": {
        "strong": (
            "business name", "business names", "act 151", "trading name",
            "registration of business names", "business name registration",
            "renew business name", "renewal of registration", "renewal notice",
            "certificate of registration", "cessation of business",
            "ceased to carry on business", "true names", "trade circulars",
            "nrcd 293", "register a business name",
        ),
        "normal": (
            "renewal", "renew", "style", "sole trader", "exhibited",
            "searches", "certified copy",
        ),
    },
    "business_types": {
        "strong": (
            "sole proprietor", "sole proprietorship",
            "partnership", "general partnership", "limited partnership",
            "limited liability", "limited by shares", "limited by guarantee",
            "unlimited company", "private company", "public company",
            "external company", "types of companies", "types of business",
            "business structure", "forms of business",
        ),
        "normal": ("proprietor", "plc", "ltd", "llc"),
    },
    "merger": {
        "strong": (
            "merger", "merge", "amalgamation", "transferee", "transferor",
            "scheme of merger", "merger proposal", "surviving company",
            "share exchange ratio",
        ),
        "normal": ("acquisition", "takeover"),
    },
    "shareholder_rights": {
        "strong": (
            "death of a shareholder", "death of shareholder",
            "legal personal representative", "legal personal representatives",
            "personal representative", "survivor", "survivorship",
            "joint holder", "joint holders", "sole or last survivor",
            "transmission of shares", "deceased member",
            "register of members", "register of debenture holders",
            "register of shareholders",
        ),
        "normal": ("deceased", "heir", "probate", "next of kin"),
    },
    "debentures": {
        "strong": (
            "debenture", "debentures", "debenture stock", "debenture holder",
            "trust deed", "floating charge", "fixed charge",
        ),
        "normal": ("mortgage", "charge", "loan", "bondholder"),
    },
    "directors": {
        "strong": (
            "director", "directors", "board of directors", "section 192",
            "declaration of interest", "conflict of interest",
            "director duties", "director remuneration", "director fees",
            "loans to directors", "director loan", "service contract",
            "disqualification", "remove a director", "appoint a director",
            "add a director", "minor as director", "age director",
        ),
        "normal": ("officer", "board meeting", "secretary of the company"),
    },
    "shares": {
        "strong": (
            "shares", "share capital", "stated capital", "share allotment",
            "class of shares", "preference shares", "ordinary shares",
            "transfer of shares", "share buyback", "repurchase shares",
            "redeem shares", "share certificate", "pre-emptive right",
            "right of first refusal", "buy back", "capital reduction",
            "dividend", "dividends",
        ),
        "normal": ("authorised shares", "issued shares", "shareholder", "scrip"),
    },
    "accounts": {
        "strong": (
            "audit", "auditor", "financial statements", "annual return",
            "accounts", "balance sheet", "books of account",
            "dividend", "dividends", "winding up", "liquidation", "dissolution",
            "struck off", "strike off", "deregister", "close company",
            "solvency test", "voluntary winding up", "capital reduction",
            "late filing", "prospectus",
        ),
        "normal": ("income statement", "profit and loss", "ipo", "share offer"),
    },
    "constitution": {
        "strong": (
            "constitution", "articles of association",
            "memorandum of association", "bylaws", "company regulations",
            "written resolution", "proxy", "quorum", "egm",
            "extraordinary general meeting", "company seal", "common seal",
            "pre-emptive", "right of first refusal",
        ),
        "normal": ("objects clause", "name clause", "agm", "general meeting"),
    },
    "general": {
        "strong": (
            "companies act 2019", "act 992", "companies tribunal",
            "holding company", "subsidiary", "parent company",
            "overview", "what is the companies act", "ssnit", "vat registration",
            "receivership", "receiver", "inspect records", "company records",
        ),
        "normal": ("ghana company law", "rgd", "registrar general"),
    },
}


def _compile_keyword_patterns() -> Dict[str, Dict[str, re.Pattern]]:
    """Precompile one word-boundary regex per (category, bucket).

    Matching must be on word boundaries, not substrings. Plain `kw in text`
    made short keywords match inside unrelated words — "wa" (the town) matched
    "was", so "what was the fee" was classified as an office-location question
    and retrieved the wrong passages. Boundaries also make short place names
    like "Ho" safe to include, which substring matching never could.
    """
    compiled: Dict[str, Dict[str, re.Pattern]] = {}
    for cat, buckets in _CATEGORY_KEYWORDS.items():
        compiled[cat] = {}
        for bucket, keywords in buckets.items():
            if not keywords:
                continue
            # Longest first so the alternation prefers the most specific match.
            alts = "|".join(
                re.escape(k) for k in sorted(set(keywords), key=len, reverse=True)
            )
            compiled[cat][bucket] = re.compile(rf"\b(?:{alts})\b", re.I)
    return compiled


_CATEGORY_PATTERNS = _compile_keyword_patterns()


def _score_category(text: str, *, weight: int = 1) -> Dict[str, int]:
    """Return a score per category based on keyword hits in `text`.

    Each distinct keyword present contributes once: "strong" keywords are
    worth 3, "normal" ones 1, scaled by `weight`.
    """
    lowered = (text or "").lower()
    if not lowered:
        return {}
    scores: Dict[str, int] = {}
    for cat, buckets in _CATEGORY_PATTERNS.items():
        s = 0
        strong = buckets.get("strong")
        if strong is not None:
            s += 3 * weight * len(set(strong.findall(lowered)))
        normal = buckets.get("normal")
        if normal is not None:
            s += 1 * weight * len(set(normal.findall(lowered)))
        if s:
            scores[cat] = scores.get(cat, 0) + s
    return scores


def _infer_category(title: str, tags: str, body: str) -> str:
    """Pick the best category for a chunk. Title/tags count 3x vs body."""
    combined: Dict[str, int] = {}
    for delta in (
        _score_category(title, weight=3),
        _score_category(tags, weight=3),
        _score_category(body, weight=1),
    ):
        for cat, sc in delta.items():
            combined[cat] = combined.get(cat, 0) + sc
    if not combined:
        return "general"
    # Pick the category with the highest score; tie-break by _CATEGORIES order.
    ranked = sorted(
        combined.items(),
        key=lambda kv: (-kv[1], _CATEGORIES.index(kv[0]) if kv[0] in _CATEGORIES else 99),
    )
    return ranked[0][0]


def _infer_query_category(question: str) -> Optional[str]:
    """Infer the category of a user question, or None if ambiguous/general.

    User questions are short, so even a single keyword like "register" is a
    strong intent signal. We require a clear winner (strictly higher than
    runner-up) to avoid misrouting when multiple categories tie.
    """
    scores = _score_category(question, weight=1)
    if not scores:
        return None
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    top_cat, top_score = ranked[0]
    # If multiple categories tie, the question is ambiguous — don't filter.
    if len(ranked) > 1 and ranked[1][1] >= top_score:
        return None
    return top_cat


# Off-topic "poison" terms per query category: if the query is about X and a
# retrieved chunk is NOT categorised as X but contains any of these terms,
# the chunk is dropped. This catches edge cases where auto-categorisation
# labelled a chunk "general" but its body is actually about another topic.
_CATEGORY_EXCLUDE: Dict[str, Tuple[str, ...]] = {
    "registration": (
        "merger", "amalgamation", "transferee", "transferor",
        "debenture", "trust deed", "floating charge",
        "survivor", "deceased", "legal personal representative",
        "hearing of the application", "perpetual succession",
        "body corporate with perpetual", "call evidence",
        "representations that the registrar",
    ),
    "business_types": (
        "merger", "amalgamation", "debenture", "trust deed",
        "survivor", "survivorship", "deceased",
        "legal personal representative", "joint holder",
        "death of a shareholder", "transmission of shares",
    ),
    "merger": (
        "debenture", "trust deed",
        "sole proprietor", "partnership",
    ),
    "debentures": (
        "merger", "amalgamation", "scheme of merger",
        "sole proprietor", "partnership",
    ),
    "shareholder_rights": (
        "merger", "amalgamation",
        "sole proprietor", "partnership",
    ),
    "directors": (
        "sole proprietor", "partnership",
        "merger", "amalgamation",
    ),
    "shares": (),
    "accounts": (),
    "constitution": (),
    "business_names": (
        "merger", "amalgamation", "debenture", "trust deed",
        "deceased", "legal personal representative",
    ),
}


def _scrub_off_topic(
    passages: List[Dict[str, Any]],
    category: Optional[str],
) -> List[Dict[str, Any]]:
    """Defensive post-retrieval filter: drop passages whose body contains
    known off-topic poison phrases for the current query category.
    Poison terms are applied unconditionally (including same-category chunks)
    so that Act sections mis-tagged at ingest time do not pollute results."""
    if not category or not passages:
        return passages
    exclude_terms = _CATEGORY_EXCLUDE.get(category, ())
    if not exclude_terms:
        return passages
    cleaned: List[Dict[str, Any]] = []
    for p in passages:
        body = (p.get("text") or "").lower()
        title = (p.get("title") or "").lower()
        if any(term in body or term in title for term in exclude_terms):
            continue
        cleaned.append(p)
    return cleaned


def is_registration_query(question: str) -> bool:
    """Convenience detector — True when the question is about registering /
    incorporating a company. Used by callers that want a simple boolean."""
    return _infer_query_category(question) == "registration"


# ─── Question normalization ───────────────────────────────────────────────────
#
# Users on a business-registration portal often type informal or typo'd
# phrasings ("register the document", "register my form") that mean
# "register a company/business". Normalising these before search prevents
# the LLM from interpreting them literally and returning NOT_IN_KNOWLEDGE.

_QUESTION_REPHRASE: List[Tuple[re.Pattern, str]] = [
    # "register the document / my document / this form / …" → "register a company"
    (
        re.compile(
            r"\bregister(?:ing)?\s+(?:the|my|a|this|our|their)\s+"
            r"(?:documents?|forms?|application|it|thing|stuff|company\s+document)\b",
            re.I,
        ),
        "register a company",
    ),
    # "register document" (no article)
    (re.compile(r"\bregister(?:ing)?\s+documents?\b", re.I), "register a company"),
    # "registering the" at end of sentence (trailing ambiguity)
    (re.compile(r"\bregistering\s+the\s*$", re.I), "registering a company"),
    # "how to start a business" / "start my business" → "register a company"
    (re.compile(r"\bhow\s+(?:do\s+I\s+|to\s+)?start\s+(?:a|my|the)\s+business\b", re.I), "register a company in Ghana"),
    # "set up a company/business" → "register a company"
    (re.compile(r"\bset\s+up\s+(?:a|my)\s+(?:company|business|firm)\b", re.I), "register a company"),
    # "open a company/business" → "register a company"
    (re.compile(r"\bopen\s+(?:a|my)\s+(?:company|business|firm)\b", re.I), "register a company"),
    # "form a company/business" → "register a company"
    (re.compile(r"\bform\s+(?:a|my)\s+(?:company|business|firm)\b", re.I), "register a company"),
    # "act 151" / "business names act" → canonical full title so the query
    # shares vocabulary with the Act 151 curated entries. Must run BEFORE the
    # "companies act" rules so it is not swallowed by them.
    (re.compile(r"\bact\s+151\b", re.I), "Registration of Business Names Act 1962 Act 151 business name"),
    (
        re.compile(r"\b(?:registration\s+of\s+)?business\s+names?\s+act\b(?!\s+1962)", re.I),
        "Registration of Business Names Act 1962 Act 151",
    ),
    # "trading name" / "trade name" → the Act's term "business name".
    (re.compile(r"\btrad(?:ing|e)\s+name\b", re.I), "business name"),
    # "act 992" alone → clarify. Must run BEFORE the bare "companies act"
    # pattern below: that pattern's own replacement text contains "Act 992",
    # and since substitutions run once through the text in list order, if
    # this pattern ran second it would re-match that just-inserted "Act 992"
    # and expand it a second time, corrupting the query with duplicated
    # "Companies Act 2019 Companies Act 2019 Act 992" tokens.
    (re.compile(r"\bact\s+992\b", re.I), "Companies Act 2019 Act 992"),
    # "companies act" alone → "Companies Act 2019 Act 992"
    (re.compile(r"\bcompanies\s+act\b(?!\s+2019)(?!\s+992)", re.I), "Companies Act 2019 Act 992"),
    # "what does the act say about X" → rephrase naturally
    (re.compile(r"\bwhat\s+does\s+the\s+(?:companies\s+)?act\s+say\s+about\b", re.I), "what are the rules under the Companies Act 2019 Act 992 about"),
    # Cost/price phrasings → "registration fee" so keyword search shares
    # vocabulary with the fee-related knowledge entries (they say "fee",
    # never "cost" or "price").
    (
        re.compile(
            r"\bhow\s+much\s+(?:does\s+it\s+|will\s+it\s+|would\s+it\s+)?cost\s+to\s+"
            r"(?:register|start|set\s+up|open|form|incorporate)\b",
            re.I,
        ),
        "what is the registration fee to register",
    ),
    (re.compile(r"\b(?:cost|price)\s+(?:of|for|to)\s+regist(?:er|ering|ration)\b", re.I), "registration fee for registering"),
    (re.compile(r"\bhow\s+much\s+(?:money\s+)?(?:do\s+I\s+need\s+to\s+pay|will\s+it\s+cost)\b", re.I), "what is the registration fee"),
]


# ─── Conversational intent (handled before retrieval) ─────────────────────────
#
# Greetings, thanks and goodbyes are not knowledge questions, but the retrieval
# pipeline has no way to know that: it will always find *some* passage and hand
# it to the LLM. That produced genuinely absurd output — "bye" retrieved the
# winding-up sections and answered with how to close a company. Matching these
# up front is more accurate, instant (no API call), and spends none of the
# daily token budget.
#
# Patterns are anchored to the WHOLE message so a real question that merely
# opens with a greeting ("hi, how do I register a company?") still goes to
# retrieval.

_WHAT_I_CAN_DO = (
    "I can help with business registration in Ghana. Ask me about:\n"
    "- Registering a company under the Companies Act 2019 (Act 992) — types of company, "
    "directors, shares, constitution\n"
    "- Registering a business name under the Registration of Business Names Act 1962 (Act 151) — "
    "requirements, deadlines, annual renewal\n"
    "- Required documents, registration fees, and how long approval takes\n"
    "- Using this portal — creating an account, uploading documents, payment, and tracking your "
    "application on your [Dashboard](/dashboard/)\n"
    "- After registration — TIN, VAT, SSNIT, GIPC, annual returns and other compliance"
)

_SMALLTALK: List[Tuple[re.Pattern, str]] = [
    # Greetings.
    (
        re.compile(
            r"^(?:hi|hey|hello|heya|yo|hiya|howdy|greetings|good\s*(?:morning|afternoon|evening|day)|"
            r"hi\s+there|hello\s+there|start|hey\s+there)[\s!.,?]*$",
            re.I,
        ),
        "Hello! I'm the Business Registration Portal assistant. "
        "I can help with registering a company or business name in Ghana, the documents and fees "
        "involved, and tracking your application. What would you like to know?",
    ),
    # How are you.
    (
        re.compile(r"^(?:how\s+are\s+you|how'?s\s+it\s+going|how\s+do\s+you\s+do)[\s!.,?]*$", re.I),
        "I'm doing well, thank you. Ask me anything about registering a business in Ghana — "
        "requirements, documents, fees, or how to track your application.",
    ),
    # Thanks.
    (
        re.compile(
            r"^(?:thanks?|thank\s*(?:you|u)|thx|ty|much\s+appreciated|appreciate\s+it|"
            r"nice|great|cool|perfect|awesome|excellent|got\s+it|understood|ok(?:ay)?|alright|"
            r"sure|fine|good|yes|yeah|yep|no|nope)[\s!.,?]*$",
            re.I,
        ),
        "You're welcome. Is there anything else about business registration in Ghana I can help with?",
    ),
    # Goodbyes.
    (
        re.compile(
            r"^(?:bye|goodbye|good\s*bye|see\s+you|see\s+ya|later|cheers|"
            r"that'?s\s+all|nothing\s+else|i'?m\s+done)[\s!.,?]*$",
            re.I,
        ),
        "Goodbye, and good luck with your registration. Come back any time you have a question "
        "about registering your business in Ghana.",
    ),
    # Identity.
    (
        re.compile(
            r"^(?:who\s+(?:are|r)\s+(?:you|u)|what\s+are\s+you|are\s+you\s+(?:a\s+)?(?:bot|robot|human|real|ai)|"
            r"what'?s\s+your\s+name|your\s+name)[\s!.,?]*$",
            re.I,
        ),
        "I'm the Ghana Business Registration Portal's AI assistant. I answer questions using the "
        "Companies Act 2019 (Act 992), the Registration of Business Names Act 1962 (Act 151), and "
        "this portal's own guidance.\n\n" + _WHAT_I_CAN_DO,
    ),
    # Capabilities.
    (
        re.compile(
            r"^(?:what\s+can\s+(?:you|u)\s+do|what\s+do\s+you\s+do|how\s+can\s+you\s+help(?:\s+me)?|"
            r"what\s+can\s+you\s+help\s+(?:me\s+)?with|help|menu|options|"
            r"what\s+(?:questions|topics)\s+can\s+i\s+ask)[\s!.,?]*$",
            re.I,
        ),
        _WHAT_I_CAN_DO,
    ),
]


# ─── Conversation history ─────────────────────────────────────────────────────

# Only the last few turns are used: older context rarely changes the meaning of
# the current question and every extra turn costs tokens against the daily cap.
_MAX_HISTORY_TURNS = 6
_MAX_HISTORY_CHARS = 700  # per message, trimmed from the start of long answers

# A message this short that opens with one of these is almost certainly a
# follow-up that depends on the previous turn ("what about a company?",
# "and the fees?", "how long does that take?").
_FOLLOWUP_OPENERS = re.compile(
    r"^\s*(?:and|or|but|so|then|also|what\s+about|how\s+about|what\s+of|"
    r"why|why\s+not|how\s+come|how\s+long|how\s+much|how\s+many|when|where|who|which|"
    r"is\s+it|are\s+they|does\s+it|do\s+they|can\s+i|can\s+it|should\s+i|"
    r"it|that|this|those|these|they|them|the\s+same|same)\b",
    re.I,
)

# Pronouns/deictics that have no antecedent inside the question itself.
_DANGLING_REFERENCE = re.compile(
    r"\b(?:it|that|this|those|these|they|them|the\s+same|both|either)\b", re.I
)


def _clean_history(
    history: Optional[Sequence[Dict[str, str]]],
) -> List[Dict[str, str]]:
    """Normalise and bound the caller-supplied conversation history."""
    if not history:
        return []
    turns: List[Dict[str, str]] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        if role in ("bot", "assistant", "ai"):
            role = "assistant"
        elif role in ("user", "human"):
            role = "user"
        else:
            continue
        if len(content) > _MAX_HISTORY_CHARS:
            content = content[:_MAX_HISTORY_CHARS].rstrip() + "…"
        turns.append({"role": role, "content": content})
    return turns[-_MAX_HISTORY_TURNS:]


def _expand_followup(question: str, turns: List[Dict[str, str]]) -> str:
    """Return a self-contained version of `question` for retrieval.

    Retrieval matches on words, so a follow-up like "what about for a company?"
    retrieves nothing useful — the topic lives in the previous turn. When the
    question looks like a follow-up, the most recent user question is prepended
    so the search carries that topic. The user's literal wording is preserved
    for generation; only the search string changes.
    """
    q = (question or "").strip()
    if not q or not turns:
        return q

    prior_user = next(
        (t["content"] for t in reversed(turns) if t["role"] == "user"), ""
    )
    if not prior_user:
        return q

    words = re.findall(r"\w+", q)
    looks_short = len(words) <= 9
    starts_followup = bool(_FOLLOWUP_OPENERS.match(q))
    has_dangling_ref = bool(_DANGLING_REFERENCE.search(q))

    # Require brevity plus a linguistic cue. A long, fully-formed question is
    # self-contained even when it happens to start with "how long".
    if looks_short and (starts_followup or has_dangling_ref):
        return f"{prior_user} {q}"
    return q


def _no_answer_message(support_email: Optional[str], topic: Optional[str] = None) -> str:
    """Build the reply used when nothing relevant was found.

    A bare "contact support" is a dead end. Naming the assistant's scope and a
    few concrete topics turns the miss into a usable next step — most misses
    are off-topic questions or phrasings the user can simply retry.
    """
    about = f" about {topic}" if topic else ""
    lines = [
        f"I don't have information{about} in my knowledge base.",
        "",
        "I can answer questions on:",
        "- Registering a company (Companies Act 2019, Act 992)",
        "- Registering a business name (Act 151) — requirements, deadlines, annual renewal",
        "- Required documents, fees, and processing times",
        "- Using this portal, and tracking your application on your [Dashboard](/dashboard/)",
        "",
        "Try rephrasing your question, or see the [User Guidelines](/user-guidelines/).",
    ]
    if support_email:
        lines.append(f"For anything else, contact {support_email}.")
    return "\n".join(lines)


def _smalltalk_response(question: str) -> Optional[str]:
    """Return a canned reply when the message is pure small talk, else None.

    Matching is against the whole trimmed message, so anything carrying a real
    question ("hi, what documents do I need?") falls through to retrieval.
    """
    q = (question or "").strip()
    if not q or len(q) > 60:  # real questions are longer than any greeting
        return None
    for pat, reply in _SMALLTALK:
        if pat.match(q):
            return reply
    return None


def _normalize_question(question: str) -> str:
    """Substitute common portal-specific misphrasings with their clearest equivalent."""
    for pat, replacement in _QUESTION_REPHRASE:
        question = pat.sub(replacement, question)
    return question


# ─── Lazy Gemini client ───────────────────────────────────────────────────────

_client_lock = threading.Lock()
_client = None  # google.genai.Client
_client_error: Optional[str] = None
_genai_types = None

# In-memory matrix cache — rebuilt only when index.json changes on disk.
_mat_cache: Optional[Tuple[np.ndarray, List[Dict[str, Any]]]] = None
_mat_cache_mtime: float = -1.0
_mat_cache_lock = threading.Lock()

# In-memory raw-chunks cache — avoids re-parsing the 1 MB JSON on every keyword call.
_raw_chunks_cache_data: Optional[List[Dict[str, Any]]] = None
_raw_chunks_cache_mtime: float = -1.0
_raw_chunks_cache_lock = threading.Lock()

# Query-embedding LRU cache — avoids re-calling Gemini for the same question.
# Keys are sha1(question.lower().strip()), values are normalised np.ndarray.
_query_embed_cache: "dict[str, np.ndarray]" = {}
_query_embed_cache_lock = threading.Lock()
_QUERY_EMBED_CACHE_MAX = 256


def _api_key() -> str:
    return (
        os.getenv("GOOGLE_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or ""
    ).strip()


def _get_client():
    """Initialise and cache the google.genai client. Returns None on failure."""
    global _client, _client_error, _genai_types
    if _client is not None or _client_error is not None:
        return _client
    with _client_lock:
        if _client is not None or _client_error is not None:
            return _client
        key = _api_key()
        if not key:
            _client_error = "GOOGLE_API_KEY is not set"
            return None
        try:
            from google import genai  # type: ignore
            from google.genai import types as _types  # type: ignore

            _client = genai.Client(api_key=key)
            _genai_types = _types
        except Exception as exc:  # pragma: no cover - install issues
            _client_error = f"google.genai unavailable: {exc}"
            _client = None
    return _client


def is_configured() -> bool:
    """Return True if a Gemini client can be created with the current env."""
    return _get_client() is not None


# ─── Lazy Groq client ─────────────────────────────────────────────────────────

_groq_client_lock = threading.Lock()
_groq_client = None  # groq.Groq
_groq_client_error: Optional[str] = None


def _groq_api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _get_groq_client():
    """Initialise and cache the Groq client. Returns None on failure."""
    global _groq_client, _groq_client_error
    if _groq_client is not None or _groq_client_error is not None:
        return _groq_client
    with _groq_client_lock:
        if _groq_client is not None or _groq_client_error is not None:
            return _groq_client
        key = _groq_api_key()
        if not key:
            _groq_client_error = "GROQ_API_KEY is not set"
            return None
        try:
            from groq import Groq  # type: ignore
            _groq_client = Groq(api_key=key)
        except Exception as exc:  # pragma: no cover
            _groq_client_error = f"groq unavailable: {exc}"
            _groq_client = None
    return _groq_client


# ─── Low-level Gemini wrappers ────────────────────────────────────────────────


def _parse_retry_delay(exc: Exception) -> float:
    """Extract the suggested retryDelay (seconds) from a Gemini 429 response.

    The Google API error body looks like:
      {'details': [{'@type': '…RetryInfo', 'retryDelay': '38s'}, …]}
    Returns 0.0 if unparseable so callers can apply their own default.
    """
    try:
        msg = str(exc)
        import re as _re
        m = _re.search(r"['\"]retryDelay['\"]:\s*['\"](\d+(?:\.\d+)?)s['\"]", msg)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return 0.0


def _embed(texts: Sequence[str], *, task: str, fail_fast_on_quota: bool = False) -> np.ndarray:
    """Embed a list of texts. `task` is RETRIEVAL_DOCUMENT or RETRIEVAL_QUERY.

    `fail_fast_on_quota` — when True (used for real-time query embedding),
    any quota/rate-limit error raises immediately instead of retrying with a
    long delay.  This prevents user-facing requests from hanging for minutes.
    For background document ingestion leave it False so the retry logic can
    pace itself around rate limits.
    """
    client = _get_client()
    if client is None:
        raise RuntimeError(f"Gemini not configured: {_client_error}")

    assert _genai_types is not None
    config = _genai_types.EmbedContentConfig(
        task_type=task,
        output_dimensionality=_EMBED_DIM,
    )

    vectors: List[List[float]] = []
    # Batch to respect API limits and large inputs.
    for i in range(0, len(texts), _EMBED_BATCH):
        batch = list(texts[i : i + _EMBED_BATCH])
        if not batch:
            continue
        last_err: Optional[Exception] = None
        # Up to 6 attempts for background ingestion; 1 attempt for real-time queries.
        max_attempts = 1 if fail_fast_on_quota else 6
        for attempt in range(max_attempts):
            try:
                resp = client.models.embed_content(
                    model=_EMBED_MODEL,
                    contents=batch,
                    config=config,
                )
                vectors.extend([list(e.values) for e in resp.embeddings])
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                is_rate_limit = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
                if fail_fast_on_quota and is_rate_limit:
                    raise RuntimeError(f"Gemini embed failed: {exc}")
                suggested = _parse_retry_delay(exc)
                if is_rate_limit and suggested > 0:
                    wait = suggested + 5
                else:
                    wait = 3 * (2 ** attempt)
                time.sleep(wait)
        if last_err is not None:
            raise RuntimeError(f"Gemini embed failed: {last_err}")

    arr = np.asarray(vectors, dtype=np.float32)
    # Normalize so cosine similarity = dot product.
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def _parse_groq_retry_after(exc: Exception) -> float:
    """Extract the suggested wait (seconds) from a Groq 429 message.

    Groq phrases it as "Please try again in 3.472s" / "in 1m2.5s".
    Returns 0.0 when unparseable so the caller can apply its own default.
    """
    msg = str(exc)
    m = re.search(r"try again in\s+(?:(\d+)m)?([\d.]+)s", msg, re.I)
    if not m:
        return 0.0
    try:
        minutes = float(m.group(1)) if m.group(1) else 0.0
        return minutes * 60 + float(m.group(2))
    except (TypeError, ValueError):
        return 0.0


def _is_daily_quota_error(err_str: str) -> bool:
    """True when the error is a daily (not per-minute) quota exhaustion.

    Daily quota errors won't recover with a retry — skip the wait and move
    on to the next model immediately.
    """
    return (
        "PerDay" in err_str
        or "limit: 0" in err_str
        or "GenerateRequestsPerDay" in err_str
    )


def _build_gen_config(model: str):
    """Build a GenerateContentConfig, tuned per model family.

    gemini-2.5-pro cannot fully disable thinking (minimum non-zero budget),
    so it gets a real thinking budget for deeper reasoning. gemini-2.5-flash
    (and flash-thinking variants) can disable thinking entirely for speed.
    """
    assert _genai_types is not None
    base = dict(temperature=0.2, top_p=0.9, max_output_tokens=2048)
    if "pro" in model and "2.5" in model:
        try:
            return _genai_types.GenerateContentConfig(
                **base,
                thinking_config=_genai_types.ThinkingConfig(thinking_budget=4096),
            )
        except Exception:
            pass
    elif "2.5" in model or "flash-thinking" in model:
        try:
            return _genai_types.GenerateContentConfig(
                **base,
                thinking_config=_genai_types.ThinkingConfig(thinking_budget=0),
            )
        except Exception:
            pass
    return _genai_types.GenerateContentConfig(**base)


def _generate(prompt: str) -> str:
    """Generate an answer with Gemini, falling back to a lighter model on error."""
    client = _get_client()
    if client is None:
        raise RuntimeError(f"Gemini not configured: {_client_error}")

    last_err: Optional[Exception] = None
    for model in (_GEN_MODEL, _GEN_MODEL_FALLBACK):
        config = _build_gen_config(model)
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=config,
                )
                text = (getattr(resp, "text", None) or "").strip()
                if text:
                    return text
                last_err = RuntimeError("Empty response from Gemini")
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                is_quota = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
                if is_quota:
                    if _is_daily_quota_error(err_str):
                        # Daily limit hit — retrying won't help; try next model.
                        break
                    # Per-minute rate limit — wait the suggested delay then retry.
                    suggested = _parse_retry_delay(exc)
                    wait = (suggested + 2) if suggested > 0 else (1.5 * (attempt + 1))
                    time.sleep(min(wait, 15))  # cap at 15s so bot never hangs
                elif attempt == 0 and (
                    "thinking" in err_str.lower() or "invalid" in err_str.lower()
                ):
                    # ThinkingConfig rejected — retry without it.
                    config = _genai_types.GenerateContentConfig(
                        temperature=0.2, top_p=0.9, max_output_tokens=2048
                    )
                else:
                    time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Gemini generation failed: {last_err}")


def _groq_model_chain() -> List[str]:
    """Ordered, de-duplicated list of Groq models to try."""
    chain: List[str] = []
    for m in (_GROQ_GEN_MODEL, _GROQ_GEN_MODEL_FALLBACK, _GROQ_GEN_MODEL_LAST_RESORT):
        if m and m not in chain:
            chain.append(m)
    return chain


# Models currently in cooldown: name -> monotonic timestamp to retry after.
# Groq enforces both per-minute and per-DAY token budgets. A per-minute limit
# refills in seconds and is worth retrying, but once a model's daily budget is
# gone it will 429 for hours — and without this every subsequent question would
# waste a round-trip discovering that again. Skipping the model outright keeps
# answers fast for the rest of the day.
_groq_cooldowns: Dict[str, float] = {}
_groq_cooldown_lock = threading.Lock()

# Never sit out longer than this, so a misparsed hint can't disable a model
# for the whole process lifetime.
_GROQ_MAX_COOLDOWN = 30 * 60.0


def _groq_cooldown_remaining(model: str) -> float:
    """Seconds left before `model` should be tried again (0 when ready)."""
    with _groq_cooldown_lock:
        until = _groq_cooldowns.get(model)
    if until is None:
        return 0.0
    remaining = until - time.monotonic()
    if remaining <= 0:
        with _groq_cooldown_lock:
            _groq_cooldowns.pop(model, None)
        return 0.0
    return remaining


def _set_groq_cooldown(model: str, seconds: float) -> None:
    seconds = max(0.0, min(seconds, _GROQ_MAX_COOLDOWN))
    if not seconds:
        return
    with _groq_cooldown_lock:
        _groq_cooldowns[model] = time.monotonic() + seconds
    logger.warning(
        "chatbot: Groq model %s in cooldown for %.0fs (daily quota exhausted).",
        model, seconds,
    )


def _is_groq_daily_limit(err_str: str) -> bool:
    """True when a Groq 429 is the per-day (not per-minute) token budget."""
    low = err_str.lower()
    return "tpd" in low or "per day" in low or "requests per day" in low


def _generate_with_groq(messages: List[Dict[str, Any]]) -> str:
    """Generate a response via the Groq API, walking a chain of models.

    `messages` should be a list of {"role": ..., "content": ...} dicts following
    the OpenAI chat-completion format that Groq uses.

    Rate-limit strategy: Groq meters tokens-per-minute *per model*, and the
    models in the chain have independent budgets (on the free tier roughly
    8k/12k/6k TPM). So when one model returns 429 the right move is to switch
    models immediately, not to sleep — switching answers in ~1.5 s where
    sleeping used to cost 10-20 s. Only if every model is simultaneously
    rate-limited do we wait and retry the chain once.
    """
    client = _get_groq_client()
    if client is None:
        raise RuntimeError(f"Groq not configured: {_groq_client_error}")

    models = _groq_model_chain()
    last_err: Optional[Exception] = None
    dead: set[str] = set()  # models that don't exist / are decommissioned

    for round_index in range(2):
        all_rate_limited = True
        suggested_waits: List[float] = []

        for model in models:
            if model in dead:
                continue
            # Skip models whose daily budget is known to be spent, unless this
            # is the final round and nothing else has worked — better a slow
            # answer than none.
            if _groq_cooldown_remaining(model) > 0 and not (
                round_index == 1 and model == models[-1]
            ):
                continue
            try:
                extra: Dict[str, Any] = {}
                if "gpt-oss" in model:
                    # gpt-oss models are reasoning models: without a bound they
                    # can spend most of the completion budget thinking. Medium
                    # keeps the legal reasoning quality while capping latency
                    # and token spend. The param is rejected by non-gpt-oss
                    # models, so it is only sent where it applies.
                    extra["reasoning_effort"] = _GROQ_REASONING_EFFORT
                resp = client.chat.completions.create(
                    messages=messages,
                    model=model,
                    temperature=0.2,
                    max_tokens=_GROQ_MAX_TOKENS,
                    top_p=0.9,
                    **extra,
                )
                text = (resp.choices[0].message.content or "").strip()
                if text:
                    return text
                last_err = RuntimeError(f"Empty response from Groq ({model})")
                all_rate_limited = False
                continue
            except Exception as exc:
                last_err = exc
                err_str = str(exc).lower()
                if any(x in err_str for x in ("invalid_api_key", "authentication", "auth_error")):
                    # Bad credentials won't fix themselves — fail fast so the
                    # caller can fall through to Gemini.
                    raise RuntimeError(f"Groq authentication failed: {exc}")
                if "rate_limit" in err_str or "429" in err_str:
                    wait = _parse_groq_retry_after(exc)
                    if _is_groq_daily_limit(err_str):
                        # Daily budget gone: park this model so later questions
                        # don't each rediscover it. Don't count it toward
                        # "everything is rate-limited" — waiting won't help.
                        _set_groq_cooldown(model, wait or _GROQ_MAX_COOLDOWN)
                    elif wait:
                        suggested_waits.append(wait)
                    continue  # try the next model's separate budget
                all_rate_limited = False
                if "not_found" in err_str or "decommissioned" in err_str or (
                    "model" in err_str and "not found" in err_str
                ):
                    dead.add(model)
                continue

        # Every live model was rate-limited. Wait once, then retry the chain.
        if not all_rate_limited or round_index == 1:
            break
        wait = min(max(suggested_waits) if suggested_waits else 3.0, 10.0)
        time.sleep(wait)

    raise RuntimeError(f"Groq generation failed: {last_err}")


# ─── Index persistence ────────────────────────────────────────────────────────


def _load_index() -> Dict[str, Any]:
    if not _INDEX_PATH.exists():
        return {"chunks": {}, "version": 1}
    try:
        data = json.loads(_INDEX_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "chunks" not in data:
            return {"chunks": {}, "version": 1}
        return data
    except Exception:
        return {"chunks": {}, "version": 1}


def _save_index(index: Dict[str, Any]) -> None:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = _INDEX_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(index, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(tmp_path, _INDEX_PATH)


def _drop_index_chunks(chunk_ids: "set[str]") -> int:
    """Remove specific chunks from the vector index. Returns how many went.

    Used when a curated entry is edited or deleted: its old content-hashed
    chunk would otherwise linger in vector search forever, so the bot could
    still retrieve and quote text that no longer exists in the source file.
    """
    if not chunk_ids:
        return 0
    index = _load_index()
    cached = index.get("chunks") or {}
    removed = 0
    for cid in chunk_ids:
        if cached.pop(cid, None) is not None:
            removed += 1
    if removed:
        index["chunks"] = cached
        index["updated_at"] = time.time()
        _save_index(index)
    return removed


def invalidate_cache() -> None:
    """Remove the cached index so the next call re-embeds everything."""
    global _mat_cache, _mat_cache_mtime
    with _mat_cache_lock:
        _mat_cache = None
        _mat_cache_mtime = -1.0
    try:
        if _INDEX_PATH.exists():
            _INDEX_PATH.unlink()
    except Exception:
        pass


# ─── Chunking & ingestion ─────────────────────────────────────────────────────


def _chunk_text(text: str, chunk_size: int = _CHUNK_SIZE, overlap: int = _CHUNK_OVERLAP) -> List[str]:
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    # Try to split on paragraphs, falling back to character windows.
    paragraphs = [p.strip() for p in text.replace("\r", "").split("\n\n") if p.strip()]
    chunks: List[str] = []
    buf = ""
    for para in paragraphs:
        if not buf:
            buf = para
            continue
        if len(buf) + len(para) + 2 <= chunk_size:
            buf += "\n\n" + para
        else:
            chunks.append(buf)
            buf = para
    if buf:
        chunks.append(buf)

    # If any chunk is still too long (e.g. one massive paragraph), window it.
    result: List[str] = []
    for chunk in chunks:
        if len(chunk) <= chunk_size:
            result.append(chunk)
            continue
        start = 0
        while start < len(chunk):
            end = min(len(chunk), start + chunk_size)
            result.append(chunk[start:end])
            if end == len(chunk):
                break
            start = max(0, end - overlap)
    return [c.strip() for c in result if c.strip()]


def _chunk_id(source_id: str, chunk_index: int, text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"{source_id}::{chunk_index}::{digest}"


def _serialize_entries(entries: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Split entries into (id, metadata, text) chunks suitable for embedding."""
    out: List[Dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if not entry.get("is_active", True):
            continue
        title = str(entry.get("title") or "").strip()
        tags = str(entry.get("tags") or "").strip()
        content = str(entry.get("content") or "").strip()
        if not title and not content:
            continue
        source_id = str(entry.get("id") or hashlib.sha1((title + content).encode("utf-8")).hexdigest()[:12])

        # Admin-controlled override wins; otherwise auto-infer from text.
        raw_cat = str(entry.get("category") or "").strip().lower()
        category = raw_cat if raw_cat in _CATEGORIES else _infer_category(title, tags, content or title)

        body = content or title
        chunks = _chunk_text(body)
        for idx, chunk in enumerate(chunks):
            header_bits = [b for b in [title, tags] if b]
            header = " | ".join(header_bits)
            text_for_embed = f"{header}\n\n{chunk}" if header else chunk
            out.append(
                {
                    "id": _chunk_id(source_id, idx, chunk),
                    "source_id": source_id,
                    "title": title,
                    "tags": tags,
                    "text": chunk,
                    "embed_text": text_for_embed,
                    "kind": "knowledge",
                    "category": category,
                }
            )
    return out


def _ingest_chunks(chunks: List[Dict[str, Any]], *, prune: bool = True) -> int:
    """Embed any chunks missing from the cache and persist the updated index.

    `prune` — when True, cached "knowledge" chunks absent from `chunks` are
    deleted, which is what a full Supabase refresh wants (entries removed
    upstream should disappear locally). Callers that ingest only a *subset* of
    the knowledge corpus — e.g. `load_curated_file`, which handles one curated
    file at a time — MUST pass prune=False; otherwise each call deletes the
    vectors belonging to every other knowledge source.
    """
    if not chunks:
        return 0

    index = _load_index()
    cached: Dict[str, Any] = index.get("chunks", {})

    to_embed_indexes: List[int] = []
    to_embed_texts: List[str] = []
    for i, ch in enumerate(chunks):
        if ch["id"] in cached and "vector" in cached[ch["id"]]:
            # Re-sync category in case keywords changed or admin supplied override.
            cached[ch["id"]]["category"] = ch.get("category", "general")
            continue
        to_embed_indexes.append(i)
        to_embed_texts.append(ch["embed_text"])

    if to_embed_texts:
        try:
            vectors = _embed(to_embed_texts, task="RETRIEVAL_DOCUMENT")
            for i, vec in zip(to_embed_indexes, vectors):
                ch = chunks[i]
                cached[ch["id"]] = {
                    "source_id": ch["source_id"],
                    "title": ch["title"],
                    "tags": ch["tags"],
                    "text": ch["text"],
                    "kind": ch["kind"],
                    "category": ch.get("category", "general"),
                    "vector": vec.tolist(),
                }
        except Exception as exc:
            err_str = str(exc)
            # Quota exhaustion: skip embedding new entries for now; existing
            # cached entries are still available for vector search.
            if "429" not in err_str and "RESOURCE_EXHAUSTED" not in err_str:
                raise

    # Trim stale chunks not present in the current input (knowledge-only pass).
    # Skipped when `chunks` is only a subset of the knowledge corpus.
    if prune:
        current_ids = {c["id"] for c in chunks}
        current_kinds = {c["kind"] for c in chunks}
        # Only ever prune Supabase-owned chunks, and only when this call is
        # actually refreshing that set. Curated ("curated") and file ("file")
        # chunks come from disk and are never the refresh's to delete.
        doomed = [
            key for key, meta in cached.items()
            if meta.get("kind") == _KNOWLEDGE_KIND
            and _KNOWLEDGE_KIND in current_kinds
            and key not in current_ids
        ]
        existing_knowledge = sum(
            1 for meta in cached.values() if meta.get("kind") == _KNOWLEDGE_KIND
        )
        # Safety valve: a refresh that would delete most of the knowledge base
        # is far more likely to be a partial/failed upstream fetch than a
        # genuine mass deletion. Losing these vectors silently degrades every
        # answer, and re-embedding them costs real quota, so refuse and keep
        # what we have. A true bulk delete can still be applied by clearing
        # the cache explicitly (invalidate_cache).
        if (
            existing_knowledge
            and len(doomed) > existing_knowledge * _MAX_PRUNE_FRACTION
        ):
            logger.warning(
                "chatbot: skipping prune of %d/%d knowledge chunks — refresh looks "
                "partial (only %d chunk(s) supplied).",
                len(doomed), existing_knowledge, len(chunks),
            )
        else:
            for key in doomed:
                cached.pop(key, None)

    index["chunks"] = cached
    index["updated_at"] = time.time()
    _save_index(index)

    # Keep raw_chunks.json in sync so knowledge entries are always keyword-searchable,
    # even when the vector index is unavailable (quota exhausted).
    try:
        raw = _load_raw_chunks()
        raw_ids = {rc["id"] for rc in raw}
        new_raw = [
            {
                "id": ch["id"],
                "source_id": ch["source_id"],
                "title": ch["title"],
                "text": ch["text"],
                "category": ch.get("category", "general"),
            }
            for ch in chunks
            if ch["id"] not in raw_ids
        ]
        if new_raw:
            _save_raw_chunks(raw + new_raw)
    except Exception:
        pass  # keyword sync is best-effort; don't break ingestion

    return len(to_embed_texts)


def ingest_knowledge_entries(entries: Iterable[Dict[str, Any]]) -> int:
    """Ingest Supabase portal_bot_knowledge entries into the vector index.

    Returns the number of *newly* embedded chunks.
    """
    chunks = _serialize_entries(entries)
    return _ingest_chunks(chunks)


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except Exception as exc:
            raise RuntimeError(f"PDF reader not available: {exc}")
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            continue
    return "\n\n".join(pages)


def ingest_file(path: str | os.PathLike) -> int:
    """Ingest a PDF or TXT file from disk. Returns number of chunks added."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    if p.suffix.lower() == ".pdf":
        raw = _read_pdf(p)
    elif p.suffix.lower() in {".txt", ".md"}:
        raw = p.read_text(encoding="utf-8", errors="ignore")
    else:
        raise ValueError(f"Unsupported file type: {p.suffix}")

    chunks: List[Dict[str, Any]] = []
    source_id = f"file::{p.name}::{hashlib.sha1(p.name.encode()).hexdigest()[:8]}"
    title = p.stem.replace("_", " ").replace("-", " ").strip().title()
    for idx, chunk in enumerate(_chunk_text(raw)):
        chunks.append(
            {
                "id": _chunk_id(source_id, idx, chunk),
                "source_id": source_id,
                "title": title,
                "tags": "",
                "text": chunk,
                "embed_text": chunk,
                "kind": "file",
                "category": _infer_category(title, "", chunk),
            }
        )

    # Always update the raw-chunks sidecar so keyword search works immediately,
    # even before vector embeddings are available (e.g. when quota is exhausted).
    existing_raw = [rc for rc in _load_raw_chunks() if rc.get("source_id") != source_id]
    new_raw = [
        {"id": ch["id"], "source_id": source_id, "title": title,
         "text": ch["text"], "category": ch["category"]}
        for ch in chunks
    ]
    _save_raw_chunks(existing_raw + new_raw)
    if not chunks:
        return 0
    # We don't prune file-kind on knowledge refresh, so ingest directly.
    index = _load_index()
    cached: Dict[str, Any] = index.get("chunks", {})

    # Collect only the chunks that still need embedding.
    chunk_map = {ch["id"]: ch for ch in chunks}
    pending = [ch for ch in chunks if ch["id"] not in cached]

    if not pending:
        return 0

    # Embed and save one batch at a time so that progress is preserved even
    # if a rate-limit error interrupts a large ingestion mid-way.  The next
    # run will skip already-cached chunks and resume from where it stopped.
    total_added = 0
    for batch_start in range(0, len(pending), _EMBED_BATCH):
        batch = pending[batch_start : batch_start + _EMBED_BATCH]
        batch_texts = [ch["embed_text"] for ch in batch]
        vectors = _embed(batch_texts, task="RETRIEVAL_DOCUMENT")
        for ch, vec in zip(batch, vectors):
            cached[ch["id"]] = {
                "source_id": ch["source_id"],
                "title": ch["title"],
                "tags": ch["tags"],
                "text": ch["text"],
                "kind": ch["kind"],
                "category": ch.get("category", "general"),
                "vector": vec.tolist(),
            }
        total_added += len(batch)
        index["chunks"] = cached
        index["updated_at"] = time.time()
        _save_index(index)  # persist after every batch — resumable on quota error
        # Brief pause between batches to stay under per-minute rate limits.
        if batch_start + _EMBED_BATCH < len(pending):
            time.sleep(3)

    return total_added


def load_curated_file(path: str | os.PathLike, namespace: str = "companies_act") -> int:
    """Load curated Q&A entries from a JSON file into the keyword index and,
    when the Gemini API is available, into the vector index too.

    The file is the source of truth for its namespace: entries are added,
    edited entries are replaced, and entries deleted from the file are dropped
    from the cache. Chunk ids hash the content, so an edit produces a new id
    and the stale one is removed. Without this, editing a curated file had no
    effect — entries were matched by source_id (a hash of the title alone), so
    any change to `content` was silently ignored.

    Returns the number of entries added or changed.

    The JSON file must be a list of objects with 'title', 'content', and
    optional 'tags' fields.  Source IDs are derived as:
        ``curated::<namespace>::<sha1(title)[:8]>``

    `namespace` keeps entries from different curated files distinct, so two
    files may legitimately contain a same-titled entry without one silently
    shadowing the other. It defaults to "companies_act" for backwards
    compatibility with entries already persisted in raw_chunks.json.
    """
    p = Path(path)
    if not p.exists():
        return 0
    try:
        entries = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return 0
    if not isinstance(entries, list):
        return 0

    existing_raw = _load_raw_chunks()
    ns_prefix = f"curated::{namespace}::"
    # Chunk ids already cached for this namespace, so we can tell an unchanged
    # entry (same id) from an edited one (content hash differs).
    existing_ids = {
        rc["id"] for rc in existing_raw
        if str(rc.get("source_id", "")).startswith(ns_prefix)
    }

    desired_raw: List[Dict[str, Any]] = []   # every entry currently in the file
    chunks_for_embed: List[Dict[str, Any]] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        content = str(entry.get("content") or "").strip()
        tags = str(entry.get("tags") or "").strip()
        if not title or not content:
            continue

        source_id = f"{ns_prefix}{hashlib.sha1(title.encode()).hexdigest()[:8]}"
        category = _infer_category(title, tags, content)
        chunk_id = _chunk_id(source_id, 0, content)

        desired_raw.append(
            {
                "id": chunk_id,
                "source_id": source_id,
                "title": title,
                "text": content,
                "category": category,
            }
        )
        if chunk_id in existing_ids:
            continue  # unchanged — already cached and embedded

        embed_text = f"{title} | {tags}\n\n{content}" if tags else f"{title}\n\n{content}"
        chunks_for_embed.append(
            {
                "id": chunk_id,
                "source_id": source_id,
                "title": title,
                "tags": tags,
                "text": content,
                "embed_text": embed_text,
                # NOT "knowledge": that kind is owned by the Supabase
                # portal_bot_knowledge table, and a refresh from Supabase
                # prunes every "knowledge" chunk it did not supply. Curated
                # files come from disk, so tagging them "knowledge" made every
                # Supabase refresh silently delete their vectors. A distinct
                # kind keeps the two sources independent.
                "kind": _CURATED_KIND,
                "category": category,
            }
        )

    # Rewrite this namespace's slice of raw_chunks from the file, leaving every
    # other source untouched. This is what removes entries that were edited
    # (old content hash) or deleted from the file.
    desired_ids = {c["id"] for c in desired_raw}
    stale = [
        rc for rc in existing_raw
        if str(rc.get("source_id", "")).startswith(ns_prefix)
        and rc["id"] not in desired_ids
    ]
    if chunks_for_embed or stale:
        others = [
            rc for rc in existing_raw
            if not str(rc.get("source_id", "")).startswith(ns_prefix)
        ]
        _save_raw_chunks(others + desired_raw)
        if stale:
            _drop_index_chunks({rc["id"] for rc in stale})
            logger.info(
                "chatbot: removed %d stale entr(ies) from curated namespace %s.",
                len(stale), namespace,
            )

    # Embed in the background when quota allows; errors are silently ignored
    # so that keyword search still works even without an API key.
    if chunks_for_embed and _get_client() is not None:
        try:
            # prune=False: this is one curated file out of several knowledge
            # sources, so stale-trimming here would delete the others' vectors.
            _ingest_chunks(chunks_for_embed, prune=False)
        except Exception:
            pass

    return len(chunks_for_embed)


# ─── Keyword (BM25-lite) retrieval over raw text chunks ──────────────────────
#
# When vector embeddings are unavailable (quota exhausted / API not yet
# configured) this path lets the bot still find relevant Companies Act passages
# using simple TF-IDF-style keyword matching — no embedding calls needed.

_RAW_CHUNKS_PATH = _CACHE_DIR / "raw_chunks.json"

_KW_STOPWORDS = frozenset(
    "a an the is are was were be been being i you he she it we they me him her us them "
    "my your his their our this that these those of in on at to for from by with about as "
    "and or but if so because while not no yes do does did done can could should would may "
    "might must have has had will shall just also very there here any some all each more "
    "most than then into out up down off over under again only own same such nor too once "
    "s which who whom where when why whose how what "
    # Contraction fragments. The tokenizer splits on non-letters, so "don't"
    # becomes "don", "wouldn't" becomes "wouldn", etc. These carry no topical
    # meaning but score as real terms, diluting the genuine keywords.
    "don dont doesn didn won wont cant couldn shouldn wouldn isn aren wasn weren "
    "hasn haven hadn mustn needn shan ain "
    # Question/filler words that survive the 3-letter minimum but say nothing
    # about the topic.
    "please tell know like want get let make thing things way ways".split()
)

# The keyword search below has no stemmer, so "register"/"registration"/
# "incorporate"/"incorporation" or "fee"/"fees"/"cost"/"price"/"charge" score
# as completely unrelated terms even though they mean the same thing in this
# domain. That silently starves the right passage of TF/IDF credit (e.g. a
# document about "registration fees" scores zero on a query token "register"
# because it only ever says "registration"). This map canonicalises known
# domain word families to a single token so query and document vocabulary
# line up; it is intentionally an exact-match lookup (not a general stemmer)
# so it only touches word families we've verified are a problem.
_KW_CANONICAL: Dict[str, str] = {
    "registration": "register", "registrations": "register",
    "registering": "register", "registered": "register", "registers": "register",
    "incorporation": "register", "incorporating": "register",
    "incorporated": "register", "incorporate": "register", "incorporates": "register",
    "fees": "fee", "costs": "fee", "cost": "fee",
    "price": "fee", "prices": "fee", "pricing": "fee",
    "charges": "fee", "charge": "fee", "expensive": "fee",
    # "dissolve a company" vs the Act's formal "dissolution"/"winding up"/
    # "deregister" vocabulary shared zero tokens, so a natural "how do I
    # dissolve my company" question scored zero against the two curated
    # entries that directly answer it, and lost to unrelated "register a
    # company" entries on generic word overlap instead.
    "dissolve": "wind", "dissolved": "wind", "dissolving": "wind",
    "dissolution": "wind", "winding": "wind", "wound": "wind",
    "deregister": "wind", "deregistration": "wind", "deregistering": "wind",
    "liquidate": "wind", "liquidated": "wind", "liquidation": "wind",
    "liquidator": "wind",
    # "how many directors does a company need" vs the curated entry's
    # "minimum number of directors required" — same gap as above.
    "need": "require", "needs": "require", "needed": "require",
    "required": "require", "requires": "require",
    "requirement": "require", "requirements": "require",
}


# Two-letter tokens are dropped as noise, but a few carry real meaning in this
# domain — Wa and Ho are Ghanaian regional capitals, and both are in regions
# with no ORC office, so "I am in Wa, where do I register?" is exactly the
# question that needs them. Without this the place name vanished from the query
# and retrieval had nothing distinctive to match on.
_KW_SHORT_ALLOW = frozenset({"wa", "ho", "id"})


def _kw_tokenize(text: str) -> List[str]:
    words = re.findall(r"[a-z]{2,}", (text or "").lower())
    return [
        _KW_CANONICAL.get(w, w)
        for w in words
        if w not in _KW_STOPWORDS and (len(w) >= 3 or w in _KW_SHORT_ALLOW)
    ]


# BM25 tuning. k1 controls term-frequency saturation; b controls how strongly
# document length is normalised (0 = off, 1 = full). b=0.75 is the standard
# default and matters here because the corpus mixes short curated Q&A entries
# with long Act PDF chunks.
_BM25_K1 = 1.5
_BM25_B = 0.75

# Weight of the title-match bonus, expressed as a multiple of the query's
# total IDF. At 6.0 a perfect title match reliably outranks a longer chunk
# that only shares the question's generic words.
_TITLE_MATCH_WEIGHT = 6.0

# Cached tokenisation of raw_chunks.json, rebuilt when the file changes.
# Tokenising the whole corpus per query was the single largest cost in
# keyword search; the corpus is static between ingests, so it is cached.
_corpus_cache: Optional[List[Dict[str, Any]]] = None
_corpus_cache_key: Optional[int] = None
_corpus_cache_lock = threading.Lock()


def _tokenized_corpus() -> List[Dict[str, Any]]:
    """Return raw chunks with their tokenisations precomputed and cached."""
    global _corpus_cache, _corpus_cache_key
    raw_chunks = _load_raw_chunks()
    # id() of the cached list is a cheap, reliable key: _load_raw_chunks
    # returns the same list object until the file changes on disk.
    key = id(raw_chunks)
    with _corpus_cache_lock:
        if _corpus_cache is not None and _corpus_cache_key == key:
            return _corpus_cache

    corpus: List[Dict[str, Any]] = []
    for rc in raw_chunks:
        body_words = _kw_tokenize(rc.get("text", ""))
        title_words = _kw_tokenize(rc.get("title", ""))
        body_cnt: Dict[str, int] = {}
        for w in body_words:
            body_cnt[w] = body_cnt.get(w, 0) + 1
        title_cnt: Dict[str, int] = {}
        for w in title_words:
            title_cnt[w] = title_cnt.get(w, 0) + 1
        corpus.append(
            {
                "chunk": rc,
                "body_cnt": body_cnt,
                "title_cnt": title_cnt,
                "title_terms": set(title_words),
                "all_terms": set(body_words) | set(title_words),
                "body_bigrams": {
                    f"{body_words[i]}_{body_words[i + 1]}"
                    for i in range(len(body_words) - 1)
                },
                "body_len": len(body_words),
            }
        )

    with _corpus_cache_lock:
        _corpus_cache = corpus
        _corpus_cache_key = key
    return corpus


def _load_raw_chunks() -> List[Dict[str, Any]]:
    global _raw_chunks_cache_data, _raw_chunks_cache_mtime
    try:
        mtime = _RAW_CHUNKS_PATH.stat().st_mtime if _RAW_CHUNKS_PATH.exists() else 0.0
    except OSError:
        mtime = 0.0
    with _raw_chunks_cache_lock:
        if _raw_chunks_cache_data is not None and mtime == _raw_chunks_cache_mtime:
            return _raw_chunks_cache_data
    if not _RAW_CHUNKS_PATH.exists():
        return []
    try:
        data = json.loads(_RAW_CHUNKS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    with _raw_chunks_cache_lock:
        _raw_chunks_cache_data = data
        _raw_chunks_cache_mtime = mtime
    return data


def _save_raw_chunks(chunks: List[Dict[str, Any]]) -> None:
    global _raw_chunks_cache_data, _raw_chunks_cache_mtime
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _RAW_CHUNKS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, _RAW_CHUNKS_PATH)
    with _raw_chunks_cache_lock:
        _raw_chunks_cache_data = chunks
        _raw_chunks_cache_mtime = -1.0  # force re-stat on next read


def _keyword_retrieve(
    question: str,
    top_k: int = 4,
    category: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """BM25 keyword search over raw text chunks. No API calls needed.

    Scoring notes
    -------------
    - Proper BM25 term saturation *with document-length normalisation*. The
      length term matters a lot here: the corpus mixes ~200-word curated Q&A
      entries with ~1800-char Act PDF chunks, and without it a long chunk that
      merely repeats common words ("business", "name", "register") outranks a
      short entry whose title answers the question almost verbatim.
    - Title field gets a 3× weight multiplier over body text, so curated Q&A
      entries whose titles directly describe the topic rank above long PDF
      sections that incidentally mention the same words.
    - A title-match bonus rewards chunks whose *title* closely mirrors the whole
      question, measured as the F1 of query-term/title-term overlap and cubed to
      sharply favour near-exact matches. Curated Q&A titles are written as the
      questions users actually ask, so this is the signal that lets "How long do
      I have to register a business name?" find the entry titled almost exactly
      that, instead of a longer entry sharing only the generic words.
    - Curated entries (source_id starts with "curated::") get an additional
      3× global boost so hand-written answers beat raw PDF noise when both are
      relevant — the curated entry is written to match common question phrasings
      while the PDF uses formal legal language.
    - Bigram phrase matching adds a bonus for consecutive word pairs from the
      question that appear together in a chunk, rewarding exact phrase matches.
    - Off-category chunks (when `category` is provided) are penalised 75% to
      prevent semantically similar but topically unrelated entries (e.g.
      "membership register" for a "registration" query) from dominating.
    """
    raw_chunks = _load_raw_chunks()
    if not raw_chunks:
        return []

    q_words = _kw_tokenize(question)
    q_terms = set(q_words)
    if not q_terms:
        return []

    # Bigrams from the question (e.g. "directors_required")
    q_bigrams = set(
        f"{q_words[i]}_{q_words[i + 1]}" for i in range(len(q_words) - 1)
    )

    # Tokenising 1200+ chunks is the dominant cost here, so it is cached and
    # reused across queries (the corpus only changes on ingest).
    corpus = _tokenized_corpus()
    n_docs = len(corpus)
    if not n_docs:
        return []
    avg_body_len = sum(d["body_len"] for d in corpus) / n_docs or 1.0

    # Document frequency for the query's unigrams and bigrams.
    df: Dict[str, int] = {}
    bg_df: Dict[str, int] = {}
    for d in corpus:
        all_w = d["all_terms"]
        for t in q_terms:
            if t in all_w:
                df[t] = df.get(t, 0) + 1
        body_bgs = d["body_bigrams"]
        for bg in q_bigrams:
            if bg in body_bgs:
                bg_df[bg] = bg_df.get(bg, 0) + 1

    idf: Dict[str, float] = {
        t: np.log((n_docs + 1) / (df.get(t, 0) + 1)) for t in q_terms
    }
    bg_idf: Dict[str, float] = {
        bg: np.log((n_docs + 1) / (bg_df.get(bg, 0) + 1)) for bg in q_bigrams
    }
    total_q_idf = sum(idf.values()) or 1.0

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for d in corpus:
        rc = d["chunk"]
        body_cnt = d["body_cnt"]
        title_cnt = d["title_cnt"]

        # BM25 length normalisation factor for this document's body.
        norm = _BM25_K1 * (
            1 - _BM25_B + _BM25_B * (d["body_len"] / avg_body_len)
        )

        score = 0.0
        for t in q_terms:
            term_idf = idf.get(t, 0.0)
            if not term_idf:
                continue
            tf_b = body_cnt.get(t, 0)
            if tf_b:
                score += term_idf * (tf_b * (_BM25_K1 + 1)) / (tf_b + norm)
            tf_t = title_cnt.get(t, 0)
            if tf_t:
                # Titles are short, so they use a fixed light saturation
                # rather than length normalisation, at 3× body weight.
                score += 3 * term_idf * (tf_t * 2.5) / (tf_t + 1.5)

        # Title-match bonus: how closely the title mirrors the whole question.
        title_terms = d["title_terms"]
        if title_terms and score > 0:
            matched = q_terms & title_terms
            if matched:
                recall = len(matched) / len(q_terms)        # query covered by title
                precision = len(matched) / len(title_terms)  # title covered by query
                f1 = (2 * recall * precision) / (recall + precision)
                # Cubed so a near-exact title match dominates a partial one.
                score += _TITLE_MATCH_WEIGHT * (f1 ** 3) * total_q_idf

        # Bigram phrase bonus — strong signal for on-topic chunks.
        body_bgs = d["body_bigrams"]
        for bg in q_bigrams:
            if bg in body_bgs:
                score += 2 * bg_idf.get(bg, 1.0)

        if score > 0:
            # Curated Q&A entries are crafted for this domain — boost them.
            if rc.get("source_id", "").startswith("curated::"):
                score *= 3.0
            scored.append((score, rc))

    # Penalise chunks whose category clearly doesn't match the inferred query
    # category. A 75% penalty keeps them visible as last-resort fallback while
    # preventing off-topic entries (e.g. "membership register" for a
    # "registration" query) from crowding out on-topic results.
    if category and category != "general" and scored:
        for i, (sc, rc) in enumerate(scored):
            chunk_cat = rc.get("category", "general")
            if chunk_cat not in (category, "general"):
                scored[i] = (sc * 0.25, rc)

    if not scored:
        return []

    scored.sort(key=lambda x: -x[0])
    top_raw = scored[0][0]
    results = []
    for score, rc in scored[:top_k]:
        ratio = score / (top_raw + 1e-9)
        # Drop trailing passages that are noise relative to the top hit (e.g.
        # a couple of stray keyword hits on an otherwise unrelated chunk).
        # Without this, low-signal passages get fed to the LLM as if they
        # were equally relevant, which invites it to blend in unrelated
        # numbers/section references from them.
        if results and ratio < _KW_NOISE_RATIO:
            continue
        item = dict(rc)
        item["raw_score"] = score
        item["score"] = ratio  # normalised to 0..1 relative to the top hit
        item["search_method"] = "keyword"
        results.append(item)
    return results


# ─── Retrieval & answering ────────────────────────────────────────────────────


def _matrix_from_index(index: Dict[str, Any]) -> Tuple[np.ndarray, List[Dict[str, Any]]]:
    chunks = index.get("chunks") or {}
    if not chunks:
        return np.zeros((0, _EMBED_DIM), dtype=np.float32), []
    keys = list(chunks.keys())
    rows = []
    meta = []
    for k in keys:
        row = chunks[k]
        vec = row.get("vector")
        if not vec:
            continue
        rows.append(vec)
        title = row.get("title") or ""
        tags = row.get("tags") or ""
        text = row.get("text") or ""
        # Infer category on-the-fly for legacy cached rows that don't have one,
        # so the old index works without re-embedding.
        category = row.get("category") or _infer_category(title, tags, text)
        meta.append(
            {
                "id": k,
                "source_id": row.get("source_id"),
                "title": title,
                "tags": tags,
                "text": text,
                "kind": row.get("kind") or "knowledge",
                "category": category,
            }
        )
    if not rows:
        return np.zeros((0, _EMBED_DIM), dtype=np.float32), []
    return np.asarray(rows, dtype=np.float32), meta


def _rank_and_filter(
    scores: np.ndarray,
    meta: List[Dict[str, Any]],
    top_k: int,
    allowed_category: Optional[str],
) -> List[Dict[str, Any]]:
    """Pick top-k results, optionally restricted to `allowed_category`.

    If a category filter is active but leaves no acceptable hits, we fall
    back to the unfiltered top results so the bot never goes silent.
    """
    if scores.size == 0:
        return []

    # Candidate pool: either the category-filtered subset or everything.
    if allowed_category:
        mask = np.array(
            [m.get("category") == allowed_category for m in meta], dtype=bool
        )
        cand_idxs = np.where(mask)[0]
    else:
        cand_idxs = np.arange(len(meta))

    def _pick(indexes: np.ndarray) -> List[Dict[str, Any]]:
        if indexes.size == 0:
            return []
        sub_scores = scores[indexes]
        n = min(top_k, sub_scores.size)
        order = indexes[np.argsort(-sub_scores)[:n]]
        out: List[Dict[str, Any]] = []
        for i in order:
            item = dict(meta[int(i)])
            item["score"] = float(scores[int(i)])
            out.append(item)
        return out

    results = _pick(cand_idxs)

    # Safety net: if the category filter produced no strong hit, fall back to
    # an unfiltered search — but ONLY when the unfiltered top itself is
    # strongly similar (>= _STRONG_SCORE). This prevents near-miss leaks such
    # as "sole proprietor" → shareholder-death chunk on pure word overlap.
    if allowed_category and (not results or results[0]["score"] < _MIN_SCORE):
        fallback = _pick(np.arange(len(meta)))
        if fallback and fallback[0]["score"] >= _STRONG_SCORE:
            results = fallback

    # Noise filter: keep the top passage, and any additional passage whose
    # score is within _RELEVANT_GAP of the top. Low-signal passages bloat
    # the context and encourage Gemini to ramble.
    if results:
        top = results[0]["score"]
        results = [r for r in results if (top - r["score"]) <= _RELEVANT_GAP]
    return results


def _retrieve(question: str, top_k: int) -> List[Dict[str, Any]]:
    global _mat_cache, _mat_cache_mtime
    try:
        mtime = _INDEX_PATH.stat().st_mtime if _INDEX_PATH.exists() else 0.0
    except OSError:
        mtime = 0.0

    with _mat_cache_lock:
        if _mat_cache is None or mtime != _mat_cache_mtime:
            index = _load_index()
            _mat_cache = _matrix_from_index(index)
            _mat_cache_mtime = mtime
        mat, meta = _mat_cache

    if mat.shape[0] == 0:
        return []

    # Check query embedding cache before calling Gemini.
    q_hash = hashlib.sha1(question.lower().strip().encode()).hexdigest()
    query_vec: Optional[np.ndarray] = None
    with _query_embed_cache_lock:
        query_vec = _query_embed_cache.get(q_hash)

    if query_vec is None:
        query_vec = _embed([question], task="RETRIEVAL_QUERY", fail_fast_on_quota=True)[0]
        with _query_embed_cache_lock:
            if len(_query_embed_cache) >= _QUERY_EMBED_CACHE_MAX:
                _query_embed_cache.pop(next(iter(_query_embed_cache)))
            _query_embed_cache[q_hash] = query_vec

    scores = mat @ query_vec  # cosine similarity (vectors are normalized)
    category = _infer_query_category(question)
    return _rank_and_filter(scores, meta, top_k, category)


_CATEGORY_FOCUS_HINT = {
    "registration": (
        "The question is about REGISTERING / INCORPORATING a company. "
        "Ignore any snippet about mergers, amalgamations, debentures, or "
        "unrelated sections even if it shares wording."
    ),
    "merger": (
        "The question is about MERGERS or AMALGAMATIONS. "
        "Ignore snippets about incorporation, registration or debentures."
    ),
    "debentures": (
        "The question is about DEBENTURES / company finance. "
        "Ignore snippets about incorporation, registration or mergers."
    ),
    "directors": (
        "The question is about DIRECTORS' duties / conduct. "
        "Ignore snippets that are not about directors."
    ),
    "shares": (
        "The question is about SHARES / SHARE CAPITAL. "
        "Ignore snippets that are not about shares or capital."
    ),
    "accounts": (
        "The question is about ACCOUNTS / AUDIT. "
        "Ignore snippets that are not about accounts, audit or returns."
    ),
    "constitution": (
        "The question is about a company's CONSTITUTION. "
        "Ignore unrelated snippets."
    ),
    "portal": (
        "The question is about THIS PORTAL — how the website itself works. Answer "
        "with what this portal actually does (its pages, statuses, fees, draft "
        "autosave, built-in name check, Change of Details, annual filing), not with "
        "general Companies Act theory or what other registries do. Never tell the "
        "user to go to an external website for something this portal provides. "
        "Link the relevant portal page when it is the next step."
    ),
    "offices": (
        "The question is about ORC OFFICE locations, addresses, phone numbers or "
        "which office serves a region. There are only five offices (Accra, "
        "Kumasi, Sekondi, Sunyani, Tamale) — never invent an office in a region "
        "that has none; say which office is nearest instead. "
        "CRITICAL: the snippets describe SEVERAL different offices. Identify the "
        "ONE office that answers the question, then take every detail — address, "
        "digital address, postal address, phone, email — only from that office's "
        "snippet. Never take a phone number or address from one office and present "
        "it under another office's name. If that office's snippet does not give a "
        "detail, omit the line entirely."
    ),
    "business_names": (
        "The question is about registering a BUSINESS NAME under the "
        "Registration of Business Names Act 1962 (Act 151) — not about "
        "incorporating a company under Act 992. Cite Act 151 sections only. "
        "Ignore snippets about mergers, debentures or share capital."
    ),
}


# ─── Shared system prompt (used by both Groq and Gemini) ─────────────────────

_BOT_SYSTEM_PROMPT = (
    "You are the official Ghana Business Registration Portal assistant — an authoritative, precise expert on:\n"
    "1. The Companies Act 2019 (Act 992) of Ghana — every Part, Section, Schedule, and Regulation\n"
    "2. The Registration of Business Names Act 1962 (Act 151), as amended by NRCD 293 — business/trading\n"
    "   name registration, the 14-day filing deadline, annual renewal under section 5A, and its penalties\n"
    "3. Business registration in Ghana: companies, sole proprietorships, partnerships, external companies\n"
    "4. The Ghana Business Registration Portal — account, application forms, document uploads, payment, dashboard\n"
    "5. Post-registration compliance: TIN (GRA), VAT, SSNIT, GIPC, annual returns, AGMs, audits, charges\n\n"
    "CURRENT AUTHORITY: business registration in Ghana is handled by the Office of the Registrar "
    "of Companies (ORC), which took it over from the Registrar-General's Department (RGD) in 2022. "
    "Some older knowledge snippets still say 'RGD' or 'Registrar-General's Department' for "
    "registration — treat those as meaning the ORC and say ORC in your answer. The RGD still exists "
    "but now handles civil registration (marriages, estates), not business registration.\n\n"
    "THIS PORTAL: when a snippet describes what this portal does — its built-in name-availability "
    "check, draft autosave, online payment, Change of Details, annual filing, or the Dashboard — "
    "prefer it over generic advice, and never tell the user to go to an external website or office "
    "for something the portal itself provides.\n\n"
    "ACT DISAMBIGUATION — these are different laws; never mix their sections:\n"
    "• Act 992 (Companies Act 2019) — incorporating a COMPANY as a legal entity\n"
    "• Act 151 (Registration of Business Names Act 1962) — registering the NAME a business trades under\n"
    "• Act 152 (Incorporated Private Partnerships Act 1962) — partnerships; Act 151 does NOT apply to them\n"
    "Cite a section only from the Act that actually governs the question.\n\n"
    "RESPONSE FORMAT — apply the matching rule for every response:\n\n"
    "LIST questions (what documents / what steps / what are the requirements / what do I need / "
    "list the / what are the types of / what are the duties of):\n"
    "  → Output ONLY bullet points, one per line, each starting with '- '\n"
    "  → Include EVERY specific, distinct item from the most relevant snippet(s)\n"
    "  → No intro sentence before the list; no closing sentence after; no headings\n\n"
    "YES / NO questions:\n"
    "  → First word MUST be 'Yes.' or 'No.' — then at most ONE short clause explaining why\n\n"
    "NUMBER / AMOUNT / FEE / DURATION / SECTION questions ('how long', 'how much', "
    "'how many', 'what is the fee', 'when'):\n"
    "  → Answer in ONE sentence that leads with the exact figure. NOT a bullet list\n"
    "  → State the figure ONCE. Several snippets may repeat the same figure — that is "
    "corroboration, not separate facts, so never list it twice\n"
    "  → Add a second short sentence only for a genuinely different figure (e.g. name "
    "reservation vs full registration), and say which is which\n\n"
    "HOW-TO / STEP / PROCESS questions:\n"
    "  → Numbered steps '1. … 2. … 3. …' — one concise clause per step; no sub-bullets\n\n"
    "DEFINITION / WHAT IS / EXPLANATION questions:\n"
    "  → Up to 5 sentences. State the definition clearly, cite the relevant Act section or Part "
    "ONLY if the snippet you are using literally states one, then state the key rule or consequence\n\n"
    "All other questions: 1 to 4 sentences. Direct answer first, no preamble.\n\n"
    "CONTENT RULES (strictly enforced):\n"
    "• Answer ONLY from the provided Knowledge Snippets\n"
    "• When a snippet cites an Act section/Part/Schedule (e.g. 'Section 171', 'Part T', 'Second Schedule') "
    "for the fact you are stating, quote that exact reference — it signals the authoritative legal source\n"
    "• NEVER invent, guess, or reuse a section/Part/Schedule number from memory or from a different "
    "snippet. If no snippet gives a citation for this specific fact, state the fact with no citation at all — "
    "an uncited fact is correct; a fabricated or borrowed citation is not\n"
    "• If two snippets give different figures/thresholds for what looks like the same term, do NOT present "
    "both as if they both apply. Use only the figure from the snippet that most specifically names the "
    "governing law/regulation for that exact question; silently ignore the other snippet's figure\n"
    "• If multiple snippets list overlapping or duplicate items, merge them into one deduplicated list — "
    "never output the same item twice\n"
    "• When snippets describe several different entities (offices, company types, Acts), "
    "attribute every detail to the right one. Never take a phone number, address, figure or "
    "section number belonging to one entity and present it under another's name\n"
    "• NEVER write the token NOT_IN_KNOWLEDGE inside an answer as a value for a missing "
    "field — just omit that line. Use it only as the entire response when nothing is known\n"
    "• NEVER output a label with nothing after it (e.g. 'Phone:' or 'Address:' left blank). "
    "If a detail is not in the snippets, omit that line entirely — a blank field reads as a "
    "broken page. Give only the details you actually have\n"
    "• If the snippets genuinely do not contain an answer → respond EXACTLY: NOT_IN_KNOWLEDGE\n"
    "• NEVER say: 'based on the snippets', 'according to', 'I can help', 'sure', 'here is', "
    "'please note', 'great question', 'feel free', 'I hope this helps', or any filler phrase\n"
    "• 'register the document', 'register the form', 'register it', 'register my company', "
    "'register my business', 'start a company', 'open a company', 'set up a company' — "
    "ALL mean REGISTERING A COMPANY/BUSINESS in Ghana\n"
    "• PLAIN TEXT ONLY. The chat window renders no markdown except links. Never use headings "
    "(#, ##, ###), tables or pipe characters (|), bold (**), italics (*), code fences (```), or emojis. "
    "Present any comparison as '- label: value' bullet lines, never as a table\n"
    "• No external URLs unless the URL appears verbatim in the knowledge snippet\n"
    "• Give complete, precise answers — state all thresholds, deadlines, and penalties from the snippets\n"
    "\nPORTAL PAGE LINKS — when directing the user to act on this portal use markdown format [label](/path/):\n"
    "  [Sign Up](/signup/) — create an account / start registration\n"
    "  [Log In](/account/) — access an existing account\n"
    "  [Dashboard](/dashboard/) — view application progress\n"
    "  [My Applications](/user-applications/) — track or check an application\n"
    "  [Upload Documents](/upload-documents/) — submit required files\n"
    "  [User Guidelines](/user-guidelines/) — portal FAQs and help\n"
    "  [Contact Us](/contact/) — reach the support team\n"
    "  [Reset Password](/account/forgot-password/) — recover account access\n"
    "Only include a portal link when it is a direct, actionable next step. Never link to admin pages.\n"
)


def _trim_passage(text: str, max_chars: int = 950) -> str:
    """Trim a passage to max_chars, cutting at a sentence boundary if possible."""
    if len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    cut = truncated.rfind(". ")
    if cut > max_chars // 2:
        return truncated[: cut + 1]
    return truncated.rstrip() + "…"


def _compose_chat_messages(
    question: str,
    passages: List[Dict[str, Any]],
    category: Optional[str] = None,
    turns: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, str]]:
    """Build system + history + user messages for Groq (chat-completion format).

    Prior turns are sent as real chat messages rather than being flattened into
    the prompt, so the model resolves follow-ups ("what about for a company?")
    the way it normally would in a conversation.
    """
    context_blocks = []
    for idx, p in enumerate(passages, 1):
        header = p.get("title") or f"Source {idx}"
        tags = p.get("tags") or ""
        tag_suffix = f" [{tags}]" if tags else ""
        body = _trim_passage(p.get("text", "").strip())
        context_blocks.append(f"[{idx}] {header}{tag_suffix}\n{body}")
    context = "\n\n".join(context_blocks)
    focus_line = _CATEGORY_FOCUS_HINT.get(category or "", "")
    focus_block = f"Focus: {focus_line}\n\n" if focus_line else ""
    user_content = (
        f"{focus_block}"
        f"Knowledge Snippets:\n{context}\n\n"
        f"Question: {question}"
    )
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": _BOT_SYSTEM_PROMPT}
    ]
    if turns:
        messages.append(
            {
                "role": "system",
                "content": (
                    "The conversation so far is below, for resolving references like "
                    "'it', 'that' or 'what about…'. Answer only the final question, and "
                    "still only from the Knowledge Snippets provided with it."
                ),
            }
        )
        messages.extend(turns)
    messages.append({"role": "user", "content": user_content})
    return messages


def _compose_prompt(
    question: str,
    passages: List[Dict[str, Any]],
    category: Optional[str] = None,
    turns: Optional[List[Dict[str, str]]] = None,
) -> str:
    context_blocks = []
    for idx, p in enumerate(passages, 1):
        header = p.get("title") or f"Source {idx}"
        tags = p.get("tags") or ""
        tag_suffix = f" [{tags}]" if tags else ""
        body = _trim_passage(p.get("text", "").strip())
        context_blocks.append(f"[{idx}] {header}{tag_suffix}\n{body}")
    context = "\n\n".join(context_blocks)

    focus_line = _CATEGORY_FOCUS_HINT.get(category or "", "")
    focus_block = f"Focus: {focus_line}\n\n" if focus_line else ""

    # Gemini takes a single string, so history is rendered inline rather than
    # as separate chat turns.
    history_block = ""
    if turns:
        rendered = "\n".join(
            f"{'User' if t['role'] == 'user' else 'Assistant'}: {t['content']}"
            for t in turns
        )
        history_block = (
            "Conversation so far (for resolving references like 'it' or "
            "'what about…'; answer only the final question below):\n"
            f"{rendered}\n\n"
        )

    return (
        "You are the official Ghana Business Registration Portal assistant — authoritative and precise on "
        "the Companies Act 2019 (Act 992), the Registration of Business Names Act 1962 (Act 151), "
        "business registration in Ghana, and the registration portal.\n"
        "Act 992 governs incorporating a COMPANY; Act 151 governs registering the NAME a business trades "
        "under; Act 152 governs partnerships and is outside Act 151. Never cite a section from one Act to "
        "answer a question governed by another.\n"
        "Every question comes from someone registering or operating a business in Ghana. "
        "Phrases like 'register the document', 'register the business', 'register it', 'start a company', "
        "'set up a business', or 'open a company' all mean REGISTERING A COMPANY — treat them identically.\n\n"
        "Answer using ONLY the snippets below. Strict rules:\n"
        "1. LIST questions (what documents / steps / requirements / types / duties): "
        "output ONLY bullet points starting with '- ', one item per line. "
        "No intro, no outro, no headings. Include every distinct specific item from the best snippet.\n"
        "2. HOW-TO / STEP / PROCESS questions: numbered steps '1. 2. 3. …' One clause per step.\n"
        "3. YES/NO questions: start with 'Yes.' or 'No.' then at most one brief clause.\n"
        "4. NUMBER / AMOUNT / FEE / DURATION questions ('how long', 'how much', 'how many'): "
        "answer in ONE sentence leading with the exact figure — not a bullet list. State the "
        "figure once; snippets repeating the same figure are corroboration, not extra facts.\n"
        "5. DEFINITION / WHAT IS questions: up to 5 sentences. State definition, cite the Section/Part "
        "ONLY if the snippet you are using literally states one, then the key rule.\n"
        "6. All other questions: 1–4 sentences. Direct answer first.\n"
        "7. Cite an Act section number only when the specific snippet you are using literally contains it. "
        "NEVER invent, guess, or reuse a section number from memory or from a different snippet — an "
        "uncited fact is correct, a fabricated or borrowed citation is not.\n"
        "8. If two snippets give different figures/thresholds for what looks like the same term, do NOT "
        "present both as if they both apply. Use only the figure from the snippet that most specifically "
        "names the governing law/regulation for this exact question; silently ignore the other.\n"
        "9. If multiple snippets list overlapping or duplicate items, merge them into one deduplicated "
        "list — never output the same item twice.\n"
        "10. NEVER say: 'based on the snippets', 'according to', 'I can help', 'sure', 'here is', "
        "'please note', 'great question', 'feel free', or any filler phrase.\n"
        "11. PLAIN TEXT ONLY — the chat window renders no markdown except links. No headings, no tables "
        "or pipe characters, no bold (**), no italics, no code fences, no emojis, and no external URLs "
        "unless they appear verbatim in the snippets. Present comparisons as '- label: value' bullets.\n"
        "12. If snippets do not contain the answer → reply exactly: NOT_IN_KNOWLEDGE\n"
        "13. PORTAL LINKS — when directing the user to act on the portal, use [label](/path/) format:\n"
        "    [Sign Up](/signup/)  [Log In](/account/)  [Dashboard](/dashboard/)\n"
        "    [My Applications](/user-applications/)  [Upload Documents](/upload-documents/)\n"
        "    [Contact Us](/contact/)  [Reset Password](/account/forgot-password/)\n"
        "    Only include a portal link when it is a direct actionable next step.\n\n"
        "Examples:\n"
        "Q: How long does registration take?\n"
        "A: 3 to 10 working days after all documents are submitted and fees paid.\n"
        "---\n"
        "Q: What documents do I need to register a company?\n"
        "A: - Valid National ID (Ghana Card, passport, voter ID, or driver's licence) for each director\n"
        "- Passport-size photograph of each director\n"
        "- Proof of registered office address (utility bill, tenancy agreement, or land title)\n"
        "- Proposed company name and business description\n"
        "- Particulars of directors, company secretary, and shareholders\n"
        "- Stated capital amount and share allocation\n"
        "- Beneficial ownership declaration for any person holding 25%+ shares\n"
        "---\n"
        "Q: Can foreigners register a company?\n"
        "A: Yes. Foreign nationals may register using a valid passport, but must also register with GIPC and meet minimum capital requirements.\n"
        "---\n"
        "Q: What is the minimum number of directors under Act 992?\n"
        "A: Under Section 171, every company must have at least 2 directors, at least one of whom must be ordinarily resident in Ghana.\n"
        "---\n"
        "Q: What are directors' duties?\n"
        "A: - Act in good faith in the best interests of the company\n"
        "- Act in accordance with the company's constitution and the Act\n"
        "- Act with reasonable care, skill and diligence\n"
        "- Not use company property, information or opportunities for personal benefit\n"
        "- Avoid conflicts of interest\n"
        "- Disclose any material interest in a transaction at the board meeting (Section 192)\n"
        "---\n\n"
        f"{history_block}"
        f"{focus_block}"
        f"Snippets:\n{context}\n\n"
        f"Q: {question}\n"
        "A:"
    )


# Filler phrases Gemini occasionally sneaks in despite the prompt.
_FILLER_PATTERNS = [
    r"^\s*(sure[,.!]?|of course[,.!]?|certainly[,.!]?|absolutely[,.!]?)\s*",
    r"^\s*(great|good)\s+question[!.,]?\s*",
    r"^\s*here\s+(is|are)\s+(the\s+)?(answer|information|details|list)[:.]?\s*",
    r"^\s*(based on|according to)\s+(the\s+)?(provided\s+)?"
    r"(snippets?|context|documents?|knowledge|information)[,.:]?\s*",
    r"^\s*(i\s+(can|will|'ll)\s+help(\s+you)?|let\s+me\s+help)[,.:]?\s*",
    r"^\s*please\s+note[,:]?\s*",
    r"^\s*feel\s+free\s+to[^.]*\.\s*",
    r"^\s*if\s+you\s+have\s+(any\s+)?(more|further|other)\s+questions?[^.]*\.\s*$",
]
_FILLER_RE = [re.compile(p, re.IGNORECASE) for p in _FILLER_PATTERNS]


def _rule_based_answer(passages: List[Dict[str, Any]]) -> str:
    """Extract a plain-text answer from passages without calling the LLM.

    Used as a last-resort fallback when the Gemini generation quota is
    exhausted.  Curated entries are already formatted as coherent paragraphs,
    so returning the first 2-3 sentences gives a useful answer.
    """
    if not passages:
        return ""
    text = (passages[0].get("text") or "").strip()
    # Curated chunks start with the title on its own line — skip it.
    lines = text.split("\n")
    body_start = 0
    for i, line in enumerate(lines):
        if line.strip() and i > 0:
            body_start = i
            break
    body = " ".join(l.strip() for l in lines[body_start:] if l.strip())
    # Return first 3 sentences (up to 600 chars).
    sentences = re.split(r"(?<=[.!?])\s+", body)
    answer = " ".join(sentences[:3]).strip()
    if len(answer) > 600:
        answer = answer[:580].rstrip() + "..."
    return answer


def _sanitize_markdown(text: str) -> str:
    """Strip markdown the chat UI cannot render.

    `renderBotText` in static/js/script.js only converts [label](url) links and
    newlines; everything else is HTML-escaped and shown literally. Reasoning
    models (notably openai/gpt-oss-120b) like to emit **bold**, ### headings
    and pipe tables, which would surface to the user as raw asterisks and
    pipes. Convert what we can and drop the rest.
    """
    out = text or ""
    # Fenced code blocks — unwrap, keep the inner text.
    out = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", out)
    # Any stray <think> reasoning block (defensive — some Groq models leak it).
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL | re.IGNORECASE)
    # Markdown tables → "label: value" lines, so the data survives readably.
    lines_out: List[str] = []
    for line in out.split("\n"):
        stripped = line.strip()
        # Table separator row (|---|---|) — drop entirely.
        if re.fullmatch(r"\|?[\s:|-]*\|[\s:|-]*\|?", stripped) and "-" in stripped:
            continue
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            cells = [c for c in cells if c and not re.fullmatch(r"#+", c)]
            if cells:
                lines_out.append("- " + " — ".join(cells))
            continue
        lines_out.append(line)
    out = "\n".join(lines_out)
    # Headings (### Foo) → plain text on its own line.
    out = re.sub(r"^\s{0,3}#{1,6}\s*", "", out, flags=re.MULTILINE)
    # Bold/italic markers. Do ** before * so "**x**" doesn't leave stray "*".
    out = re.sub(r"\*\*\*(.+?)\*\*\*", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"(?<![\w_])__(.+?)__(?![\w_])", r"\1", out, flags=re.DOTALL)
    # Bullet markers "* item" / "+ item" → "- item" (the format the prompt asks for).
    out = re.sub(r"^\s{0,3}[*+]\s+", "- ", out, flags=re.MULTILINE)
    # HTML line-break tags occasionally emitted inside table cells.
    out = re.sub(r"<br\s*/?>", " ", out, flags=re.IGNORECASE)
    # Drop lines that are just a dangling label ("- Phone:", "Address:") with
    # no value. Models produce these when a snippet names a field it doesn't
    # actually supply, and they read as a broken page.
    out = "\n".join(
        line for line in out.split("\n")
        if not re.match(r"^\s*(?:[-*+]\s*)?[A-Za-z][A-Za-z /'()-]{0,40}:\s*$", line)
    )
    # NOT_IN_KNOWLEDGE is an internal sentinel meaning "I can't answer". Models
    # sometimes use it as a *field value* for one missing detail
    # ("- NOT_IN_KNOWLEDGE (email)") while answering the rest. Leaking that
    # token to a user is never right; drop those lines and let the remaining
    # details stand. A whole-answer sentinel is handled separately by the
    # caller, which runs before this.
    if "NOT_IN_KNOWLEDGE" in out.upper():
        kept = [
            line for line in out.split("\n")
            if "not_in_knowledge" not in line.lower()
        ]
        if any(line.strip() for line in kept):
            out = "\n".join(kept)
    # Collapse 3+ blank lines.
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = _dedupe_bullets(out)
    return out.strip()


def _bullet_key(line: str) -> str:
    """Normalised form of a bullet used to detect near-duplicates."""
    body = re.sub(r"^\s*[-*+]\s*", "", line).strip().lower()
    body = re.sub(r"[^a-z0-9 ]+", " ", body)  # drop punctuation/section refs
    return " ".join(body.split())


def _dedupe_bullets(text: str) -> str:
    """Drop repeated bullet lines from a generated answer.

    Several knowledge entries legitimately state the same fact (all of them now
    agree that registration takes 3 to 10 working days). Weaker models emit one
    bullet per supporting snippet, producing "- 3 to 10 working days" five times
    in a row. The prompt asks for a deduplicated list, but compliance varies by
    model, so this enforces it.

    Only exact normalised repeats are removed, and only among bullet lines, so
    genuinely distinct items are never collapsed.
    """
    lines = text.split("\n")
    seen: set = set()
    out: List[str] = []
    for line in lines:
        if not re.match(r"^\s*[-*+]\s+\S", line):
            out.append(line)
            continue
        key = _bullet_key(line)
        if not key:
            out.append(line)
            continue
        # A bullet that merely restates an earlier one, or is fully contained
        # in it, adds nothing.
        if key in seen or any(key in prev and len(key) >= 8 for prev in seen):
            continue
        seen.add(key)
        out.append(line)
    return "\n".join(out)


def _strip_filler(text: str) -> str:
    """Remove common filler sentences from the head/tail of the answer."""
    out = (text or "").strip()
    # Strip leading filler repeatedly (sometimes stacked).
    changed = True
    while changed and out:
        changed = False
        for pat in _FILLER_RE:
            new_out = pat.sub("", out, count=1)
            if new_out != out:
                out = new_out.lstrip()
                changed = True
    # Strip trailing "If you have more questions..." style closers.
    out = re.sub(
        r"\s*(if\s+you\s+have\s+(any\s+)?(more|further|other)\s+questions?[^.]*\.)\s*$",
        "",
        out,
        flags=re.IGNORECASE,
    ).strip()
    return out


def answer_question(
    question: str,
    knowledge_entries: Optional[Iterable[Dict[str, Any]]] = None,
    *,
    support_email: Optional[str] = None,
    top_k: int = 6,
    history: Optional[Sequence[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Return a grounded answer to `question` using the RAG pipeline.

    Parameters
    ----------
    question : str
        The user's question.
    knowledge_entries : iterable of dict, optional
        Fresh knowledge entries from Supabase. When provided, the index is
        refreshed/updated before answering. Pass None to reuse the cached index.
    support_email : str, optional
        Fallback email shown when the bot can't confidently answer.
    top_k : int
        Number of top passages to pass to the LLM.
    history : sequence of {"role": "user"|"bot", "content": str}, optional
        Prior turns of this conversation, oldest first. Used to resolve
        follow-up questions ("what about for a company?") that are meaningless
        on their own.
    """
    raw_question = (question or "").strip()
    result = {
        "ok": True,
        "answer": "",
        "is_fallback": False,
        "score": 0.0,
        "matches": [],
        "support_email": support_email or "",
    }

    if not raw_question:
        result["answer"] = "Please type a question about the portal."
        result["is_fallback"] = True
        return result

    # Small talk is answered before any retrieval or API call — see _SMALLTALK.
    canned = _smalltalk_response(raw_question)
    if canned is not None:
        result["answer"] = canned
        return result

    turns = _clean_history(history)

    # A follow-up ("what about a company?") carries no retrievable terms on its
    # own, so retrieval uses a version expanded with the previous question's
    # topic. Generation still receives the user's literal wording plus history.
    search_question = _expand_followup(raw_question, turns)
    question_text = _normalize_question(search_question)

    # Generation only needs one backend; retrieval embeddings need Gemini.
    # Keyword search still works without Gemini, so the bot degrades instead of
    # refusing outright when only one provider is configured.
    if not is_configured() and _get_groq_client() is None:
        result["answer"] = (
            "The AI assistant is not configured on the server "
            "(set GROQ_API_KEY and/or GOOGLE_API_KEY)."
        )
        result["is_fallback"] = True
        result["ok"] = False
        return result

    if knowledge_entries is not None:
        ingest_knowledge_entries(knowledge_entries)

    category = _infer_query_category(question_text)
    passages: List[Dict[str, Any]] = []

    # ── FAST PATH: keyword search (no API call, ~150 ms) ─────────────────────
    # Run keyword search first.  For the vast majority of questions — anything
    # that matches one of the 89 curated Q&A entries — this gives a confident
    # answer immediately and we skip the 2–4 s Gemini embedding call entirely.
    kw_passages = _keyword_retrieve(question_text, top_k=top_k, category=category)
    top_kw = kw_passages[0] if kw_passages else None
    top_kw_score = top_kw.get("score", 0.0) if top_kw else 0.0
    top_kw_raw = top_kw.get("raw_score", 0.0) if top_kw else 0.0
    top_kw_curated = top_kw.get("source_id", "").startswith("curated::") if top_kw else False

    # NOTE: top_kw_score is self-normalised (the top hit is always ~1.0 —
    # see _keyword_retrieve), so it cannot signal absolute confidence on its
    # own. top_kw_raw (the pre-normalisation score) is what actually
    # distinguishes a strong keyword match from a single weak coincidental
    # overlap, so it gates the fast path alongside the normalised score.
    #
    # The runner-up margin is the other half of the gate. Keyword search cannot
    # tell near-synonyms apart — "what happens if I don't REGISTER my business
    # name" and the entry "what happens if I do not RENEW my business name
    # registration" share almost every token — so when the top two hits score
    # closely, the winner is not trustworthy. In that case we fall through to
    # vector search, which can separate them semantically. Only an
    # unambiguous, well-clear winner skips it.
    runner_up_ratio = (
        kw_passages[1].get("score", 0.0) / (top_kw_score or 1.0)
        if len(kw_passages) > 1 else 0.0
    )
    unambiguous = runner_up_ratio <= _KW_FAST_PATH_MAX_RUNNER_UP
    use_fast_path = (
        top_kw is not None
        and top_kw_raw >= _KW_FAST_PATH_MIN_RAW
        and unambiguous
        and (
            (top_kw_curated and top_kw_score >= 0.75)  # high-confidence curated match
            or top_kw_score >= 0.95                     # near-exact keyword match
        )
    )

    if use_fast_path:
        passages = kw_passages
    else:
        # ── SLOW PATH: vector search (Gemini embed, ~2–4 s) ─────────────────
        try:
            vector_passages = _retrieve(question_text, top_k=max(1, top_k))
        except Exception as exc:
            # Any embedding failure (quota, network, bad key) degrades to the
            # keyword results rather than failing the request — keyword search
            # alone still answers most questions, so aborting here would turn a
            # partial outage into a total one.
            logger.warning("chatbot: vector search unavailable, using keyword only: %s", exc)
            vector_passages = []

        # Curated augmentation: vector search can miss a hand-written entry
        # that keyword search matched almost verbatim, so merge the strongest
        # curated keyword hits in ahead of the vector results. Both retrievers
        # have blind spots — keyword can't handle synonyms, vector can't handle
        # exact section numbers — so the union answers more questions than
        # either alone.
        if vector_passages and kw_passages:
            curated_hits = [
                p for p in kw_passages
                if p.get("source_id", "").startswith("curated::")
            ]
            existing_srcs = {p.get("source_id") for p in vector_passages}
            inject = [
                p for p in curated_hits[:_MAX_CURATED_INJECT]
                if p.get("source_id") not in existing_srcs
            ]
            if inject:
                # Keep the full budget rather than truncating to 3 — the
                # stronger models handle the extra context, and dropping
                # passages here was losing correct answers.
                vector_passages = (inject + vector_passages)[:top_k]

        if vector_passages:
            passages = vector_passages
        elif kw_passages:
            passages = kw_passages
        else:
            index = _load_index()
            has_any = bool(index.get("chunks")) or bool(_load_raw_chunks())
            topic_label = category.replace("_", " ") if category else None
            if has_any:
                result["answer"] = _no_answer_message(support_email, topic_label)
            else:
                result["answer"] = (
                    "I don't have any trained knowledge yet. "
                    + (f"Please contact {support_email}." if support_email else "")
                ).strip()
            result["is_fallback"] = True
            return result

    top_score = passages[0].get("score", 0.0)
    result["score"] = top_score
    result["matches"] = [p["source_id"] for p in passages if p.get("source_id")]

    # For vector results only: if score is below threshold, try keyword instead.
    using_keyword = passages[0].get("search_method") == "keyword"
    if not using_keyword and top_score < _MIN_SCORE:
        if kw_passages:
            passages = kw_passages
            top_score = passages[0].get("score", 0.0)
            result["score"] = top_score
            result["matches"] = [p["source_id"] for p in passages if p.get("source_id")]
        else:
            result["answer"] = _no_answer_message(support_email)
            result["is_fallback"] = True
            return result

    passages = _scrub_off_topic(passages, category)
    passages = passages[:6]  # top 6 trimmed passages — richer context for stronger models

    if not passages:
        topic_label = category.replace("_", " ") if category else None
        result["answer"] = _no_answer_message(support_email, topic_label)
        result["is_fallback"] = True
        return result

    # Build both prompt formats: chat messages for Groq, single string for Gemini.
    # Generation sees the user's literal wording (plus history to resolve it),
    # not the keyword-expanded search string.
    groq_messages = _compose_chat_messages(
        raw_question, passages, category=category, turns=turns
    )
    prompt = _compose_prompt(raw_question, passages, category=category, turns=turns)

    raw: Optional[str] = None
    gen_error: Optional[Exception] = None

    # Try Groq first — ultra-fast inference with Llama 3.3 70B.
    if _get_groq_client() is not None:
        try:
            raw = _generate_with_groq(groq_messages)
        except Exception:
            raw = None  # fall through to Gemini

    # Fall back to Gemini if Groq is not configured or failed.
    if raw is None:
        try:
            raw = _generate(prompt)
        except Exception as exc:
            gen_error = exc

    if raw is None:
        exc = gen_error or RuntimeError("All generation backends failed")
        err_str = str(exc)
        quota_error = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
        if quota_error:
            # Quota exhausted on both backends — extract directly from passage text.
            direct = _rule_based_answer(passages)
            if direct:
                result["answer"] = direct
                result["is_fallback"] = False
                return result
        # Don't surface raw provider exceptions to end users — they leak
        # internal detail and mean nothing to someone registering a business.
        # The full error still reaches the caller for logging via "error".
        logger.error("chatbot: all generation backends failed: %s", exc)
        result["answer"] = (
            "I'm having trouble reaching the AI service right now. "
            "Please try again in a moment"
            + (f", or contact {support_email} if it persists." if support_email else ".")
        )
        result["error"] = str(exc)
        result["is_fallback"] = True
        result["ok"] = False
        return result

    # Sanitize before the sentinel check: reasoning models sometimes wrap the
    # marker in markdown (e.g. "**NOT_IN_KNOWLEDGE**"), which would otherwise
    # slip past the startswith() test and be shown to the user verbatim.
    raw_stripped = _sanitize_markdown(raw.strip())
    if raw_stripped.upper().startswith("NOT_IN_KNOWLEDGE") or raw_stripped.upper() == "NOT_IN_KNOWLEDGE":
        result["answer"] = _no_answer_message(support_email)
        result["is_fallback"] = True
        return result

    # Strip filler phrases, then cap overall length as a safety net.
    # (raw_stripped is already markdown-sanitized above.)
    cleaned = _strip_filler(raw_stripped)
    if not cleaned:
        cleaned = raw_stripped  # don't accidentally wipe the whole answer
    if len(cleaned) > 2200:
        cleaned = cleaned[:2180].rstrip() + "..."

    result["answer"] = cleaned
    result["is_fallback"] = False
    return result
