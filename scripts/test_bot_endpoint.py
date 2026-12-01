"""Exercise the /bot-ask/ HTTP endpoint the way the chat widget does.

Covers the view wiring that the RAG-level tests skip: form parsing, the
conversation-history payload, and rejection of malformed input.

    python scripts/test_bot_endpoint.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "portal.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402


def main() -> int:
    # ALLOWED_HOSTS doesn't include Django's default "testserver" host.
    client = Client(SERVER_NAME="127.0.0.1")
    failures = 0

    def post(label, data, expect_status=200):
        nonlocal failures
        resp = client.post("/bot-ask/", data)
        ok = resp.status_code == expect_status
        body = {}
        if resp["Content-Type"].startswith("application/json"):
            body = json.loads(resp.content)
        answer = (body.get("answer") or "").replace("\n", " ")
        if not ok:
            failures += 1
        print(f"[{'PASS' if ok else 'FAIL'}] {label} -> {resp.status_code} {answer[:110]}")
        return body

    # Small talk should answer without touching retrieval.
    body = post("greeting", {"question": "hi"})
    if "assistant" not in (body.get("answer") or "").lower():
        print("       ! expected a greeting reply")
        failures += 1

    # A real question.
    post("real question", {"question": "How long do I have to register a business name?"})

    # Follow-up with history — must resolve "how long do I have?" against it.
    history = json.dumps(
        [
            {"role": "user", "content": "How do I register a business name?"},
            {"role": "bot", "content": "Furnish a statement to the Registrar."},
        ]
    )
    body = post("follow-up w/ history", {"question": "How long do I have?", "history": history})
    if "fourteen" not in (body.get("answer") or "").lower() and "14" not in (body.get("answer") or ""):
        print("       ! follow-up did not resolve to the 14-day answer")
        failures += 1

    # Malformed history must be ignored, not crash the request.
    post("malformed history", {"question": "What is Act 151?", "history": "{not json"})
    post("history wrong type", {"question": "What is Act 151?", "history": '"a string"'})
    post("history junk items", {"question": "What is Act 151?", "history": '[1, 2, {"role":"x"}]'})

    # Validation.
    post("empty question", {"question": "   "}, expect_status=400)
    resp = client.get("/bot-ask/")
    if resp.status_code != 405:
        print(f"[FAIL] GET should be 405, got {resp.status_code}")
        failures += 1
    else:
        print("[PASS] GET rejected with 405")

    print(f"\n{'All endpoint checks passed.' if not failures else f'{failures} check(s) FAILED.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
