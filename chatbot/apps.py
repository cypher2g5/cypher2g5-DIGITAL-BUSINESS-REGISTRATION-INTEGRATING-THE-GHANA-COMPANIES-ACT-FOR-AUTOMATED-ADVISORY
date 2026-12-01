"""Django AppConfig for the chatbot package.

On server startup, any PDF/TXT files already present in chatbot/data/ are
ingested into the vector index in a background thread so the first request
is never blocked.  New files dropped into data/ are picked up on the next
server restart (or via `python manage.py ingest_documents`).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from django.apps import AppConfig

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent / "data"
_SUPPORTED = {".pdf", ".txt", ".md"}

# Curated Q&A files loaded on startup, as (filename, source_id namespace).
# The "companies_act" namespace must stay unchanged — entries already
# persisted in raw_chunks.json use it, and changing it would re-add them all
# as duplicates.
# NOTE: portal_knowledge.json is deliberately absent — it is pushed to
# Supabase by `manage.py seed_knowledge` and reaches the index from there.
_CURATED_FILES = (
    ("companies_act_knowledge.json", "companies_act"),
    ("business_names_act_knowledge.json", "business_names_act"),
    ("orc_offices_knowledge.json", "orc_offices"),
    ("portal_system_knowledge.json", "portal_system"),
)


def _warmup_groq() -> None:
    """Send a minimal dummy request to Groq so the TCP connection is open
    before the first real user question arrives. Errors are silently ignored."""
    try:
        from chatbot.rag import _get_groq_client, _GROQ_GEN_MODEL
        client = _get_groq_client()
        if client is None:
            return
        client.chat.completions.create(
            messages=[{"role": "user", "content": "hi"}],
            model=_GROQ_GEN_MODEL,
            max_tokens=1,
            temperature=0.0,
        )
        logger.debug("chatbot: Groq connection warmed up.")
    except Exception:
        pass  # warm-up failure is non-fatal


def _warmup_embeddings() -> None:
    """Open the Gemini embedding connection ahead of the first question.

    Cold-starting this client costs ~4 s (TLS + auth) versus ~0.4 s once warm,
    and every question that misses the keyword fast path needs a query
    embedding — so without this the first user pays that cost.
    """
    try:
        from chatbot.rag import _embed, is_configured
        if not is_configured():
            return
        _embed(["warmup"], task="RETRIEVAL_QUERY", fail_fast_on_quota=True)
        logger.debug("chatbot: embedding connection warmed up.")
    except Exception:
        pass  # warm-up failure is non-fatal


def _warmup_keyword_index() -> None:
    """Precompute the tokenised keyword corpus (~1200 chunks).

    The first keyword search otherwise pays ~150 ms to tokenise the whole
    corpus; afterwards it is cached and searches run in ~10 ms.
    """
    try:
        from chatbot.rag import _tokenized_corpus
        _tokenized_corpus()
        logger.debug("chatbot: keyword corpus tokenised and cached.")
    except Exception:
        pass


def _background_ingest() -> None:
    """Ingest every supported file in chatbot/data/ that is not yet cached."""
    try:
        from chatbot.rag import ingest_file, is_configured, load_curated_file, _load_raw_chunks

        # Always load curated Q&A entries — works even without an API key
        # because they only need raw_chunks.json for keyword search.
        # Each file gets its own namespace so same-titled entries in different
        # files don't collide on source_id.
        for filename, namespace in _CURATED_FILES:
            curated_path = _DATA_DIR / filename
            if not curated_path.exists():
                continue
            try:
                added = load_curated_file(curated_path, namespace=namespace)
                if added:
                    logger.info(
                        "chatbot: loaded %d new curated entries from %s.",
                        added, curated_path.name,
                    )
            except Exception as exc:
                logger.error(
                    "chatbot: failed to load curated knowledge from %s: %s",
                    curated_path.name, exc,
                )

        # Pre-warm the raw_chunks in-memory cache so the first keyword search
        # is instant (avoids a disk read on the first user question).
        try:
            _load_raw_chunks()
            logger.debug("chatbot: raw_chunks cache warmed.")
        except Exception:
            pass

        # Pre-warm the tokenised keyword corpus and both API connections so the
        # first real request pays none of the cold-start cost.
        _warmup_keyword_index()
        _warmup_groq()
        _warmup_embeddings()

        if not is_configured():
            logger.warning(
                "chatbot: GOOGLE_API_KEY not set — skipping document ingestion."
            )
            return

        files = [p for p in _DATA_DIR.iterdir() if p.suffix.lower() in _SUPPORTED]
        if not files:
            logger.info("chatbot: no files in data/ to ingest.")
            return

        for path in files:
            try:
                added = ingest_file(path)
                if added:
                    logger.info("chatbot: ingested %s (%d new chunks).", path.name, added)
                else:
                    logger.debug("chatbot: %s already cached, skipped.", path.name)
            except Exception as exc:
                logger.error("chatbot: failed to ingest %s: %s", path.name, exc)
    except Exception as exc:
        logger.error("chatbot: background ingest error: %s", exc)


class ChatbotConfig(AppConfig):
    name = "chatbot"
    verbose_name = "Chatbot RAG"

    def ready(self) -> None:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        t = threading.Thread(target=_background_ingest, daemon=True, name="chatbot-ingest")
        t.start()
