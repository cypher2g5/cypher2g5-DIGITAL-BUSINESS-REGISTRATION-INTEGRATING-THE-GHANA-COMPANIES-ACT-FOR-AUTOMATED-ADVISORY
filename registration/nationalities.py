"""Nationality list from Geocoded API with bundled fallback."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from urllib.error import URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

GEOCODED_COUNTRIES_URL = "https://api.geocoded.me/countries?fields=name,nationality&limit=300"
PINNED_NATIONALITIES = ("Ghanaian",)

FALLBACK_NATIONALITIES = (
    "Ghanaian",
    "Nigerian",
    "British",
    "American",
    "French",
    "German",
    "Chinese",
    "Indian",
    "South African",
    "Ivorian",
    "Togolese",
    "Burkinabe",
    "Beninese",
    "Liberian",
    "Sierra Leonean",
    "Gambian",
    "Cameroonian",
    "Kenyan",
    "Canadian",
    "Australian",
    "Lebanese",
    "Italian",
    "Spanish",
    "Dutch",
    "Swiss",
    "Turkish",
    "Brazilian",
    "Mexican",
    "Japanese",
    "Korean",
    "Egyptian",
    "Moroccan",
    "Saudi Arabian",
    "Emirati",
    "Pakistani",
    "Bangladeshi",
    "Filipino",
    "Malaysian",
    "Singaporean",
    "Swedish",
    "Norwegian",
    "Danish",
    "Belgian",
    "Portuguese",
    "Polish",
    "Russian",
    "Ukrainian",
    "Ethiopian",
    "Rwandan",
    "Ugandan",
    "Tanzanian",
    "Zambian",
    "Zimbabwean",
    "Namibian",
    "Botswanan",
    "Mauritian",
    "Senegalese",
    "Malian",
    "Nigerien",
    "Chadian",
    "Congolese",
    "Gabonese",
    "Guinean",
)


def _order_nationalities(names: list[str]) -> list[str]:
    remaining = sorted({name.strip() for name in names if (name or "").strip()}, key=str.casefold)
    ordered: list[str] = []
    for pinned in PINNED_NATIONALITIES:
        if pinned in remaining:
            ordered.append(pinned)
            remaining.remove(pinned)
    return ordered + remaining


@lru_cache(maxsize=1)
def get_nationality_list() -> tuple[str, ...]:
    """Return nationality demonyms (e.g. Ghanaian) from the Geocoded countries API."""
    try:
        request = Request(
            GEOCODED_COUNTRIES_URL,
            headers={"Accept": "application/json", "User-Agent": "business-registration-portal/1.0"},
        )
        with urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("Nationality API unavailable, using fallback list: %s", exc)
        return FALLBACK_NATIONALITIES

    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        logger.warning("Nationality API returned unexpected payload; using fallback list.")
        return FALLBACK_NATIONALITIES

    names: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        nationality = (item.get("nationality") or "").strip()
        if nationality:
            names.add(nationality)

    if len(names) < 50:
        logger.warning("Nationality API returned too few entries; using fallback list.")
        return FALLBACK_NATIONALITIES

    return tuple(_order_nationalities(list(names)))
