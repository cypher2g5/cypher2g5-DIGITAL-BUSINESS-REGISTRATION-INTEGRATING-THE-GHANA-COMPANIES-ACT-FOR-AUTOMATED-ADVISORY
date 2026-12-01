"""Management command: seed the bot knowledge base with portal and Ghana registration content.

Usage
-----
  # Insert all entries (skips if already seeded):
  python manage.py seed_knowledge

  # Replace all previously seeded entries with fresh ones:
  python manage.py seed_knowledge --replace

  # Also trigger immediate vector embedding after seeding:
  python manage.py seed_knowledge --embed
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import django
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_KNOWLEDGE_FILE = _DATA_DIR / "portal_knowledge.json"
_SEED_AUTHOR = "system::seed"


class Command(BaseCommand):
    help = "Seed the portal_bot_knowledge table with comprehensive Ghana registration content."

    def add_arguments(self, parser):
        parser.add_argument(
            "--replace",
            action="store_true",
            default=False,
            help="Delete all previously seeded entries before inserting fresh ones.",
        )
        parser.add_argument(
            "--embed",
            action="store_true",
            default=False,
            help="Trigger immediate vector embedding after seeding (requires GOOGLE_API_KEY).",
        )

    def handle(self, *args, **options):
        # ── Load knowledge file ──────────────────────────────────────────────
        if not _KNOWLEDGE_FILE.exists():
            raise CommandError(f"Knowledge file not found: {_KNOWLEDGE_FILE}")

        try:
            entries = json.loads(_KNOWLEDGE_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            raise CommandError(f"Failed to read knowledge file: {exc}")

        if not isinstance(entries, list):
            raise CommandError("Knowledge file must be a JSON array of entry objects.")

        self.stdout.write(f"Loaded {len(entries)} entries from {_KNOWLEDGE_FILE.name}.")

        # ── Connect to Supabase ──────────────────────────────────────────────
        try:
            from registration.supabase_client import get_service_supabase_client
        except Exception as exc:
            raise CommandError(f"Cannot import Supabase client: {exc}")

        supabase = get_service_supabase_client()
        if supabase is None:
            raise CommandError(
                "Supabase is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
            )

        # ── Optionally delete existing seeded entries ────────────────────────
        if options["replace"]:
            self.stdout.write("Deleting previously seeded entries …")
            try:
                supabase.table("portal_bot_knowledge").delete().eq(
                    "created_by_email", _SEED_AUTHOR
                ).execute()
                self.stdout.write(self.style.SUCCESS("  Existing seeded entries removed."))
            except Exception as exc:
                raise CommandError(f"Failed to delete existing entries: {exc}")
        else:
            # Check whether seeded entries already exist — skip if so.
            try:
                resp = (
                    supabase.table("portal_bot_knowledge")
                    .select("id", count="exact")
                    .eq("created_by_email", _SEED_AUTHOR)
                    .limit(1)
                    .execute()
                )
                existing = getattr(resp, "count", None) or len(resp.data or [])
                if existing:
                    self.stdout.write(
                        self.style.WARNING(
                            f"  {existing} seeded entries already exist. "
                            "Run with --replace to refresh them."
                        )
                    )
                    return
            except Exception:
                pass  # If check fails, proceed to insert anyway.

        # ── Validate and prepare entries ─────────────────────────────────────
        now_iso = timezone.now().isoformat()
        prepared = []
        skipped = 0

        for raw in entries:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            title = str(raw.get("title") or "").strip()
            content = str(raw.get("content") or "").strip()
            if not title or not content:
                skipped += 1
                continue
            raw_tags = raw.get("tags", "")
            if isinstance(raw_tags, list):
                tags = ", ".join(str(t).strip() for t in raw_tags if str(t).strip())
            else:
                tags = str(raw_tags or "").strip()
            is_active = raw.get("is_active", True)
            if isinstance(is_active, str):
                is_active = is_active.strip().lower() not in {"false", "0", "no", "off"}
            prepared.append(
                {
                    "title": title[:200],
                    "tags": tags[:300],
                    "content": content[:6000],
                    "is_active": bool(is_active),
                    "created_by_email": _SEED_AUTHOR,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )

        if not prepared:
            raise CommandError(
                f"No valid entries found in the knowledge file. Skipped: {skipped}."
            )

        if skipped:
            self.stdout.write(
                self.style.WARNING(f"  Skipped {skipped} invalid entries (missing title/content).")
            )

        # ── Insert in batches of 50 ──────────────────────────────────────────
        batch_size = 50
        inserted = 0
        self.stdout.write(f"Inserting {len(prepared)} entries …")
        for start in range(0, len(prepared), batch_size):
            batch = prepared[start : start + batch_size]
            try:
                supabase.table("portal_bot_knowledge").insert(batch).execute()
                inserted += len(batch)
                self.stdout.write(f"  Inserted batch {start // batch_size + 1}: {len(batch)} entries.")
            except Exception as exc:
                raise CommandError(f"Insert failed at batch {start // batch_size + 1}: {exc}")

        self.stdout.write(
            self.style.SUCCESS(
                f"\nDone. {inserted} knowledge entr{'y' if inserted == 1 else 'ies'} seeded successfully."
            )
        )

        # ── Optionally embed immediately ─────────────────────────────────────
        if options["embed"]:
            self.stdout.write("\nTriggering vector embedding …")
            try:
                from chatbot.rag import ingest_knowledge_entries, is_configured

                if not is_configured():
                    self.stdout.write(
                        self.style.WARNING(
                            "  GOOGLE_API_KEY not set — skipping embedding. "
                            "Entries will be embedded on the next bot request."
                        )
                    )
                else:
                    all_entries = [
                        {
                            "id": p.get("id"),
                            "title": p["title"],
                            "tags": p["tags"],
                            "content": p["content"],
                            "is_active": p["is_active"],
                        }
                        for p in prepared
                    ]
                    new_chunks = ingest_knowledge_entries(all_entries)
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"  Embedded {new_chunks} new chunk(s) into the vector index."
                        )
                    )
            except Exception as exc:
                self.stdout.write(
                    self.style.WARNING(f"  Embedding step failed (non-fatal): {exc}")
                )
