"""Recompute the topic category stored on every cached chunk.

Each chunk is tagged with a category at ingest time, and retrieval penalises
chunks whose category doesn't match the question's. That tag is therefore only
as good as the keyword table that produced it — when categories are added or
keywords change, every chunk ingested earlier keeps its old, now-wrong tag.

That is not cosmetic. Entries about this portal that were ingested before the
"portal" category existed were filed under "registration"; a portal question
then scored them at 25% and they lost to weaker entries, so the bot answered
questions about its own features from generic Companies Act text.

Run this after editing _CATEGORY_KEYWORDS or adding a category. It rewrites
raw_chunks.json and index.json in place and prints what moved. Idempotent.

    python scripts/recompute_categories.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from chatbot import rag  # noqa: E402

_RAW = _ROOT / "chatbot/cache/raw_chunks.json"
_INDEX = _ROOT / "chatbot/cache/index.json"


def main() -> int:
    if not _RAW.exists():
        print("No raw_chunks.json — nothing to recompute.")
        return 0

    raw = json.loads(_RAW.read_text(encoding="utf-8"))
    index = json.loads(_INDEX.read_text(encoding="utf-8")) if _INDEX.exists() else None
    indexed = (index or {}).get("chunks") or {}

    # The vector index carries tags, which sharpen categorisation; raw_chunks
    # does not, so borrow them where the same chunk exists in both.
    tags_by_id = {cid: (meta.get("tags") or "") for cid, meta in indexed.items()}

    moves: Counter = Counter()
    changed_raw = 0
    for chunk in raw:
        old = chunk.get("category") or "general"
        new = rag._infer_category(
            chunk.get("title") or "",
            tags_by_id.get(chunk["id"], ""),
            chunk.get("text") or "",
        )
        if new != old:
            chunk["category"] = new
            changed_raw += 1
            moves[f"{old} -> {new}"] += 1

    changed_index = 0
    for cid, meta in indexed.items():
        old = meta.get("category") or "general"
        new = rag._infer_category(
            meta.get("title") or "",
            meta.get("tags") or "",
            meta.get("text") or "",
        )
        if new != old:
            meta["category"] = new
            changed_index += 1

    if not changed_raw and not changed_index:
        print(f"Categories already up to date ({len(raw)} chunks).")
        return 0

    _RAW.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    if index is not None and changed_index:
        _INDEX.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    print(f"Recategorised {changed_raw} raw chunk(s), {changed_index} indexed chunk(s).\n")
    for move, count in moves.most_common(20):
        print(f"  {count:>5}  {move}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
