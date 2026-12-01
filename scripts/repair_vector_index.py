"""Re-embed any chunk present in raw_chunks.json but missing from index.json.

The vector index and the keyword sidecar (raw_chunks.json) can drift apart —
for example when an ingest run is interrupted by an embedding quota error, or
when a partial knowledge ingest prunes vectors it did not re-add. Keyword
search keeps working in that state, but vector search silently loses those
passages, so answers get noticeably worse with no visible error.

This script rebuilds the missing vectors from raw_chunks.json. It is
idempotent and resumable: it skips anything already embedded and saves after
every batch, so re-running it after a quota error picks up where it stopped.

    python scripts/repair_vector_index.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

# settings.py parses .env; load it the same way so the script works standalone.
_ENV = _ROOT / ".env"
if _ENV.exists():
    for _line in _ENV.read_text(encoding="utf-8").splitlines():
        _s = _line.strip()
        if not _s or _s.startswith("#") or "=" not in _s:
            continue
        _k, _v = _s.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())

from chatbot import rag  # noqa: E402  (import after sys.path/env setup)


def main() -> int:
    if not rag.is_configured():
        print("ERROR: Gemini is not configured (GOOGLE_API_KEY missing/invalid).")
        return 1

    raw_chunks = rag._load_raw_chunks()
    if not raw_chunks:
        print("raw_chunks.json is empty — nothing to repair.")
        return 0

    index = rag._load_index()
    cached = index.get("chunks", {})

    missing = [rc for rc in raw_chunks if rc["id"] not in cached]

    # Orphans: vectors whose chunk is no longer in raw_chunks.json. These
    # accumulate when a source file is re-ingested and text extraction shifts
    # chunk boundaries (the id is a content hash, so the old chunks are never
    # overwritten). They are stale duplicates of text that is already indexed
    # under its current id, so dropping them removes redundant passages from
    # vector search without losing any content.
    raw_ids = {rc["id"] for rc in raw_chunks}
    orphans = [k for k in cached if k not in raw_ids]

    print(
        f"raw chunks: {len(raw_chunks)}  vectors: {len(cached)}  "
        f"missing: {len(missing)}  orphaned: {len(orphans)}"
    )

    if orphans:
        for k in orphans:
            cached.pop(k, None)
        index["chunks"] = cached
        index["updated_at"] = time.time()
        rag._save_index(index)
        print(f"Removed {len(orphans)} orphaned vector(s).")

    if not missing:
        print(f"Vector index is complete: {len(cached)} chunks.")
        return 0

    batch_size = rag._EMBED_BATCH
    repaired = 0
    for start in range(0, len(missing), batch_size):
        batch = missing[start : start + batch_size]
        # raw_chunks.json has no 'tags' field; title + body matches how
        # _serialize_entries builds embed_text closely enough for retrieval.
        texts = [
            f"{rc.get('title') or ''}\n\n{rc.get('text') or ''}".strip()
            for rc in batch
        ]
        try:
            vectors = rag._embed(texts, task="RETRIEVAL_DOCUMENT")
        except Exception as exc:
            print(f"\nStopped at {repaired}/{len(missing)}: {exc}")
            print("Progress was saved — re-run this script to resume.")
            return 1

        for rc, vec in zip(batch, vectors):
            cached[rc["id"]] = {
                "source_id": rc.get("source_id"),
                "title": rc.get("title") or "",
                "tags": "",
                "text": rc.get("text") or "",
                "kind": "file" if str(rc.get("source_id", "")).startswith("file::") else "knowledge",
                "category": rc.get("category") or "general",
                "vector": vec.tolist(),
            }
        repaired += len(batch)

        index["chunks"] = cached
        index["updated_at"] = time.time()
        rag._save_index(index)  # persist per batch so the run is resumable
        print(f"  embedded {repaired}/{len(missing)}", flush=True)

        if start + batch_size < len(missing):
            time.sleep(3)  # stay under the per-minute rate limit

    # No cache invalidation needed: _mat_cache reloads on index.json mtime change.
    print(f"\nDone. Vector index now holds {len(cached)} chunks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
