"""Re-tag cached curated chunks so a Supabase refresh stops deleting them.

Curated entries loaded from chatbot/data/*.json used to be stored with
kind="knowledge" — the same kind used for rows synced from the Supabase
portal_bot_knowledge table. Because a Supabase refresh prunes every
"knowledge" chunk it did not itself supply, each refresh silently deleted the
vectors for all curated entries (Companies Act, Act 151 and ORC offices).
Keyword search still found them, so the symptom was quietly degraded answers
rather than an outright failure.

They are now stored as kind="curated". This migrates chunks already in the
cache. Idempotent — safe to re-run.

    python scripts/migrate_curated_kind.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

_INDEX = _ROOT / "chatbot/cache/index.json"
_CURATED_PREFIX = "curated::"
_CURATED_KIND = "curated"


def main() -> int:
    if not _INDEX.exists():
        print("No index.json — nothing to migrate.")
        return 0

    index = json.loads(_INDEX.read_text(encoding="utf-8"))
    chunks = index.get("chunks") or {}

    changed = 0
    for meta in chunks.values():
        source_id = str(meta.get("source_id") or "")
        if source_id.startswith(_CURATED_PREFIX) and meta.get("kind") != _CURATED_KIND:
            meta["kind"] = _CURATED_KIND
            changed += 1

    if not changed:
        print(f"Already migrated — no curated chunks needed re-tagging "
              f"({len(chunks)} chunks total).")
        return 0

    _INDEX.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    print(f"Re-tagged {changed} curated chunk(s) to kind={_CURATED_KIND!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
