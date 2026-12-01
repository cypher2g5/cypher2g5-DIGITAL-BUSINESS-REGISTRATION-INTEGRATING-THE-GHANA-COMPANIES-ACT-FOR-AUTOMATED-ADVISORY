"""Ghana ISIC (Rev. 4 style) structured code list helpers."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / "data" / "isic_ghana_2010.json"

# Keep the in-page search payload lean: cap the extra activity keywords per class.
_MAX_KEYWORDS_PER_CLASS = 60
_WORD_RE = re.compile(r"[a-z0-9]+")


@lru_cache(maxsize=1)
def load_isic_dataset() -> dict:
    if not DATA_PATH.exists():
        raise FileNotFoundError(
            f"ISIC dataset missing at {DATA_PATH}. Run scripts/build_isic_data.py first."
        )
    with DATA_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def get_isic_sections() -> list[dict]:
    return list(load_isic_dataset().get("sections", []))


def get_isic_broad_structure() -> list[dict]:
    return list(load_isic_dataset().get("broad_structure", []))


def get_isic_entries(*, level: str | None = None) -> list[dict]:
    entries = list(load_isic_dataset().get("entries", []))
    if level:
        return [entry for entry in entries if entry.get("level") == level]
    return entries


def _keywords_from(text: str) -> list[str]:
    return [word for word in _WORD_RE.findall((text or "").lower()) if len(word) > 2]


@lru_cache(maxsize=1)
def get_isic_class_search_entries() -> tuple[dict, ...]:
    """Class-level entries enriched with keywords pulled from their sub-activities.

    The picker only lets users register against class codes, but a person rarely
    knows the code or its formal wording — they think in plain activity terms
    ("laundry", "barber", "poultry"). We fold every activity description that
    belongs to a class into a keyword bag so searching by code, the class wording,
    OR a natural-language activity all surface the right class.
    """
    entries = list(load_isic_dataset().get("entries", []))

    activities_by_class: dict[str, list[str]] = defaultdict(list)
    for entry in entries:
        if entry.get("level") == "activity":
            class_code = str(entry.get("class") or "").strip()
            if class_code:
                activities_by_class[class_code].append(str(entry.get("description") or ""))

    result: list[dict] = []
    for entry in entries:
        if entry.get("level") != "class":
            continue
        code = str(entry.get("code") or "").strip()
        if not code:
            continue
        description = str(entry.get("description") or "").strip()
        # Words already in the class wording are matched directly, so only keep the
        # *extra* terms contributed by the activities to keep the keyword bag focused.
        described = set(_keywords_from(description))
        extra: list[str] = []
        seen: set[str] = set(described)
        for activity_desc in activities_by_class.get(code, []):
            for word in _keywords_from(activity_desc):
                if word in seen:
                    continue
                seen.add(word)
                extra.append(word)
                if len(extra) >= _MAX_KEYWORDS_PER_CLASS:
                    break
            if len(extra) >= _MAX_KEYWORDS_PER_CLASS:
                break
        result.append({
            "code": code,
            "description": description,
            "keywords": " ".join(extra),
        })
    return tuple(result)


def find_isic_codes(query: str, *, limit: int = 25) -> list[dict]:
    needle = (query or "").strip().lower()
    if not needle:
        return []

    matches: list[dict] = []
    for entry in get_isic_entries():
        code = str(entry.get("code", ""))
        description = str(entry.get("description", ""))
        if needle in code.lower() or needle in description.lower():
            matches.append(entry)
            if len(matches) >= limit:
                break
    return matches


def get_isic_code(code: str) -> dict | None:
    target = (code or "").strip()
    if not target:
        return None
    for entry in get_isic_entries():
        if entry.get("code") == target and entry.get("level") in {"class", "division", "group"}:
            return entry
    for entry in get_isic_entries():
        if entry.get("code") == target:
            return entry
    return None
