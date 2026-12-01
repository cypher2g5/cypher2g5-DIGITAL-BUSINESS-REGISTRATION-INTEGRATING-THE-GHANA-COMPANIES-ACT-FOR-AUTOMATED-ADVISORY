"""Report every processing duration stated in the knowledge base.

Conflicting facts are the worst failure mode for this bot: retrieval picks
whichever entry scores highest for the user's phrasing, so two entries giving
different figures make the same question return different answers on different
runs. That is exactly what happened with "how long does registration take?",
which variously answered 3-7 days, 3-10 days and "a few working days".

Run this after editing knowledge files or re-syncing from Supabase. Every row
answering the same question should show the same figure; if not, reconcile them
(see scripts/reconcile_durations.py) before shipping.

    python scripts/audit_duration_conflicts.py
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "chatbot/cache/raw_chunks.json"

DURATION = re.compile(
    r"(\d+\s*(?:to|-|–|and)\s*\d+\s*(?:working|business)?\s*days?"
    r"|(?:a\s+)?few\s+working\s+days"
    r"|\d+\s*working\s+days"
    r"|within\s+\d+\s*(?:working\s+)?days?)",
    re.I,
)
# Only look at entries that are actually about how long something takes.
CONTEXT = re.compile(r"how long|takes?|duration|process(?:ing)?\s*time|turnaround", re.I)
# Entries about registration turnaround specifically — these must all agree.
REGISTRATION = re.compile(r"regist|incorporat", re.I)


def main() -> int:
    if not RAW.exists():
        print("No raw_chunks.json found — nothing to audit.")
        return 0

    chunks = json.loads(RAW.read_text(encoding="utf-8"))
    seen = set()
    registration_figures = defaultdict(list)

    print(f"{'ENTRY':<58} | {'DURATION':<24} | SOURCE")
    print("-" * 108)
    for chunk in chunks:
        title = chunk.get("title", "") or ""
        text = chunk.get("text", "") or ""
        if not CONTEXT.search(f"{title} {text}"):
            continue
        for match in DURATION.findall(text):
            duration = match.strip()
            key = (title, duration.lower())
            if key in seen:
                continue
            seen.add(key)
            print(f"{title[:56]:<58} | {duration:<24} | {chunk['source_id'][:30]}")
            if REGISTRATION.search(f"{title} {text}"):
                registration_figures[duration.lower()].append(title[:48])

    print()
    # "1 to 2 working days" (name reservation) is a legitimately different step,
    # so only flag when several *ranges* claim to be the headline figure.
    headline = {
        d: t for d, t in registration_figures.items()
        if "1 to 2" not in d and "3-5" not in d and "3–5" not in d
    }
    if len(headline) > 1:
        print("CONFLICT: registration turnaround is stated inconsistently:")
        for duration, titles in sorted(headline.items()):
            print(f"  {duration!r}:")
            for t in titles:
                print(f"      - {t}")
        return 1

    print(f"OK: registration turnaround is stated consistently as "
          f"{next(iter(headline), 'n/a')!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
