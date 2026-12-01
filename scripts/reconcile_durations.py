"""Reconcile stale and self-contradicting facts in the knowledge cache.

Why this exists
---------------
Two failure modes, both fixed here by literal text swaps:

1. Conflicting figures. Three separate entries answered "how long does
   registration take?" with three different durations — "3 to 7 working days",
   "a few working days" and "3 to 10 working days". Retrieval picks whichever
   entry scores highest for the phrasing used, so the same question returned a
   different answer run to run.

2. Guidance that contradicts the portal. Some entries predate features this
   portal now has and send users elsewhere — most damagingly, telling them to
   search an external RGD site for name availability that the registration
   form checks as you type.

The authoritative figure is 3 to 10 working days: it is what the portal's own
detailed entry and the curated Companies Act entry both state, and it is the
range the LLM can support with the surrounding detail (name reservation 1-2
days, expedited options, delay causes).

This rewrites the outliers in the cached chunks so every entry agrees. It is
idempotent — running it again reports nothing to change.

    python scripts/reconcile_durations.py

NOTE: entries whose source_id is a UUID came from the Supabase
`portal_bot_knowledge` table. This script fixes the local cache only. If
Supabase is reconnected and re-synced, those rows will overwrite the fix, so
the same edit must also be made in Supabase (or via the admin Bot Training
page) to make it permanent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

_RAW = _ROOT / "chatbot/cache/raw_chunks.json"
_INDEX = _ROOT / "chatbot/cache/index.json"

# (substring to find, replacement). Kept as literal text swaps so the
# surrounding wording of each entry is preserved.
_REPLACEMENTS = [
    # --- Conflicting processing durations (see module docstring) ---
    (
        "Registration review normally takes 3 to 7 working days",
        "Registration review normally takes 3 to 10 working days",
    ),
    (
        "Company registration typically takes a few working days",
        "Company registration typically takes 3 to 10 working days",
    ),
    # --- Guidance that sends users away for something this portal does ---
    # The portal checks name availability as you type, but this entry told
    # users to go to an external RGD site instead, so the bot answered "how do
    # I check if my name is available?" by directing them off the portal.
    (
        "1. Visit the Registrar General's Department (RGD) name search tool at "
        "www.rgd.gov.gh, or visit the RGD office at High Street, Accra.",
        "1. Type your proposed name into the registration form on this portal — "
        "it checks availability as you type and warns you of any conflict.",
    ),
    # --- Superseded authority: ORC took business registration over from the
    # RGD in 2022, so entries naming the RGD as the company registrar are out
    # of date and made the bot name the wrong body.
    (
        "The Registrar General's Department (RGD) is the Ghana government agency "
        "responsible for the registration of companies, businesses, and partnerships.",
        "The Office of the Registrar of Companies (ORC) is the Ghana government "
        "agency responsible for the registration of companies, businesses and "
        "partnerships. It took this role over from the Registrar-General's "
        "Department (RGD) in 2022; the RGD now handles civil registration only.",
    ),
]


def _patch(text: str) -> tuple[str, bool]:
    changed = False
    for old, new in _REPLACEMENTS:
        if old in text:
            text = text.replace(old, new)
            changed = True
    return text, changed


def main() -> int:
    if not _RAW.exists():
        print("No raw_chunks.json — nothing to reconcile.")
        return 0

    raw = json.loads(_RAW.read_text(encoding="utf-8"))
    raw_hits = 0
    for chunk in raw:
        patched, changed = _patch(chunk.get("text", "") or "")
        if changed:
            chunk["text"] = patched
            raw_hits += 1
            print(f"  raw_chunks: {chunk.get('title')!r}")

    index_hits = 0
    index = None
    if _INDEX.exists():
        index = json.loads(_INDEX.read_text(encoding="utf-8"))
        for meta in (index.get("chunks") or {}).values():
            patched, changed = _patch(meta.get("text", "") or "")
            if changed:
                meta["text"] = patched
                index_hits += 1

    if not raw_hits and not index_hits:
        print("Durations already consistent — nothing to change.")
        return 0

    _RAW.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    if index is not None and index_hits:
        _INDEX.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    print(f"\nPatched {raw_hits} raw chunk(s) and {index_hits} indexed chunk(s).")
    print(
        "Note: the embedding vectors are unchanged. That is fine — only the "
        "figure inside the text differs, so retrieval still matches the same "
        "entries and the LLM now reads a consistent number."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
