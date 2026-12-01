"""Management command: ingest documents into the chatbot vector index.

Usage
-----
  # Ingest everything already in chatbot/data/:
  python manage.py ingest_documents

  # Download the Companies Act PDF first, then ingest:
  python manage.py ingest_documents --download-companies-act

  # Force re-embed even if already cached:
  python manage.py ingest_documents --force
"""

from __future__ import annotations

import os
import ssl
import urllib.request
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
_CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "cache"

COMPANIES_ACT_URL = (
    "https://www.gipc.gov.gh/wp-content/uploads/2023/04/COMPANIES-ACT-2019-ACT-992.pdf"
)
COMPANIES_ACT_FILENAME = "COMPANIES-ACT-2019-ACT-992.pdf"


def _download_pdf(url: str, dest: Path) -> None:
    """Download `url` to `dest` with a browser-like User-Agent."""
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0 Safari/537.36"
            )
        },
    )
    with urllib.request.urlopen(req, context=ctx, timeout=120) as resp:
        dest.write_bytes(resp.read())


class Command(BaseCommand):
    help = "Ingest PDF/TXT files from chatbot/data/ into the RAG vector index."

    def add_arguments(self, parser):
        parser.add_argument(
            "--download-companies-act",
            action="store_true",
            default=False,
            help="Download the Ghana Companies Act 2019 PDF before ingesting.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            default=False,
            help="Delete the cached index and re-embed everything from scratch.",
        )

    def handle(self, *args, **options):
        _DATA_DIR.mkdir(parents=True, exist_ok=True)

        try:
            from chatbot.rag import ingest_file, invalidate_cache, is_configured
        except Exception as exc:
            raise CommandError(f"Cannot import chatbot.rag: {exc}")

        if not is_configured():
            raise CommandError(
                "GOOGLE_API_KEY is not set. Set it in your .env file and restart."
            )

        if options["force"]:
            self.stdout.write("Clearing cached index …")
            invalidate_cache()

        if options["download_companies_act"]:
            dest = _DATA_DIR / COMPANIES_ACT_FILENAME
            if dest.exists():
                self.stdout.write(
                    self.style.WARNING(
                        f"{COMPANIES_ACT_FILENAME} already exists — skipping download. "
                        "Use --force to re-embed it."
                    )
                )
            else:
                self.stdout.write(f"Downloading {COMPANIES_ACT_FILENAME} …")
                try:
                    _download_pdf(COMPANIES_ACT_URL, dest)
                    size_kb = dest.stat().st_size // 1024
                    self.stdout.write(
                        self.style.SUCCESS(f"Downloaded ({size_kb} KB) → {dest}")
                    )
                except Exception as exc:
                    raise CommandError(f"Download failed: {exc}")

        supported = {".pdf", ".txt", ".md"}
        files = [p for p in _DATA_DIR.iterdir() if p.suffix.lower() in supported]

        if not files:
            self.stdout.write(
                self.style.WARNING(
                    f"No files found in {_DATA_DIR}. "
                    "Drop PDF/TXT files there or use --download-companies-act."
                )
            )
            return

        total_new = 0
        for path in files:
            self.stdout.write(f"Ingesting {path.name} …")
            try:
                added = ingest_file(path)
                total_new += added
                if added:
                    self.stdout.write(
                        self.style.SUCCESS(f"  OK {path.name}: {added} new chunks embedded.")
                    )
                else:
                    self.stdout.write(f"  OK {path.name}: already cached, nothing new.")
            except Exception as exc:
                self.stdout.write(
                    self.style.ERROR(f"  FAIL {path.name}: {exc}")
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"\nDone. {total_new} new chunk(s) embedded across {len(files)} file(s)."
            )
        )
