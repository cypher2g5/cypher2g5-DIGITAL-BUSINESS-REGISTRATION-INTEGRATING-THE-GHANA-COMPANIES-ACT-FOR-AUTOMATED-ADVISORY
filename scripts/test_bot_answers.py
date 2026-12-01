"""Smoke-test the chatbot RAG pipeline against a spread of real questions.

Prints each answer plus the retrieval score and whether the bot fell back to
"contact support", so regressions in retrieval or generation are visible at a
glance.

    python scripts/test_bot_answers.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

_ENV = _ROOT / ".env"
if _ENV.exists():
    for _line in _ENV.read_text(encoding="utf-8").splitlines():
        _s = _line.strip()
        if not _s or _s.startswith("#") or "=" not in _s:
            continue
        _k, _v = _s.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())

from chatbot import rag  # noqa: E402

QUESTIONS = [
    # Act 151 — business names
    "What is Act 151?",
    "How long do I have to register a business name?",
    "Do I need to renew my business name every year?",
    "What particulars must a business name registration statement contain?",
    "What happens if I don't register my business name?",
    "Can I appeal if the Registrar refuses my business name?",
    "What do I do when I stop carrying on business?",
    # Act 992 — companies
    "What is the minimum number of directors under Act 992?",
    "What are directors' duties?",
    "What types of companies can I register in Ghana?",
    # Portal / practical
    "What documents do I need to register a company?",
    "How long does the registration process take?",
    "How can I track my application?",
    "How much does it cost to register a company?",
    # Cross-Act disambiguation
    "What is the difference between a business name and a company?",
    # Simple / conversational
    "Can foreigners register a company in Ghana?",
]


def main() -> int:
    if not rag.is_configured():
        print("WARNING: Gemini not configured; Groq-only run.")

    fallbacks = 0
    for q in QUESTIONS:
        t0 = time.time()
        try:
            res = rag.answer_question(q, support_email="support@example.com")
        except Exception as exc:
            print(f"\n### {q}\n  EXCEPTION: {exc}")
            fallbacks += 1
            continue
        elapsed = time.time() - t0
        ans = (res.get("answer") or "").strip()
        flag = "FALLBACK" if res.get("is_fallback") else "ok"
        if res.get("is_fallback"):
            fallbacks += 1
        print(f"\n### {q}")
        print(f"  [{flag}] score={res.get('score', 0):.3f} {elapsed:.1f}s")
        for line in ans.split("\n"):
            print(f"  | {line}")

    print(f"\n{'=' * 60}")
    print(f"{len(QUESTIONS) - fallbacks}/{len(QUESTIONS)} answered; {fallbacks} fallback(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
