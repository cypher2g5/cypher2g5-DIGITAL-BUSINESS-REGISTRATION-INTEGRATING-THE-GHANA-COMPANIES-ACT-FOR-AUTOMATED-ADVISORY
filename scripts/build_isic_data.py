"""Build structured ISIC JSON from the Ghana Statistical Service source text."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / "registration" / "data" / "isic_ghana_2010_source.txt"
OUTPUT_PATH = ROOT / "registration" / "data" / "isic_ghana_2010.json"
TRANSCRIPT_CANDIDATES = [
    Path.home()
    / ".cursor"
    / "projects"
    / "c-Users-user-Desktop-business-registration-portal"
    / "agent-transcripts"
    / "a5004687-74af-4ea4-b874-e70e1b6fad27"
    / "a5004687-74af-4ea4-b874-e70e1b6fad27.jsonl",
    ROOT
    / ".cursor"
    / "projects"
    / "c-Users-user-Desktop-business-registration-portal"
    / "agent-transcripts"
    / "a5004687-74af-4ea4-b874-e70e1b6fad27"
    / "a5004687-74af-4ea4-b874-e70e1b6fad27.jsonl",
]

SECTION_LINE_RE = re.compile(
    r"^([A-U])\s+(.+)$"
)
DIVISION_LINE_RE = re.compile(
    r"^(\d{2})\s+(.+)$"
)
GROUP_LINE_RE = re.compile(
    r"^(\d{3})\s+(.+)$"
)
CLASS_LINE_RE = re.compile(
    r"^(\d{4})\s+(.+)$"
)
DETAIL_LINE_RE = re.compile(
    r"^(\d{4})\s+(.+)$"
)
PAGE_MARKER_RE = re.compile(r"^\d+\s+of\s+\d+$")
HEADER_RE = re.compile(r"^INTERNATIONAL STANDARD INDUSTRIAL CLASSIFICATION \(ISIC\)$")
SKIP_PREFIXES = (
    "Code Description",
    "Section Division Description Page",
    "BROAD STRUCTURE",
    "The individual categories",
    "GHANA STATISTICAL SERVICE",
    "SEPTEMBER 2010",
    "INTERNATIONAL STANDARD",
    "INDUSTRIAL",
    "CLASSIFICATION",
    "[ISIC]",
    "STRUCTURED CODE LIST",
    "Water supply; sewerage",
    "Activities of households",
    "♥",
)

BROAD_STRUCTURE_OVERRIDES = {
    "E": {
        "divisions": "36 - 39",
        "description": "Water supply; sewerage, waste management and remediation activities",
        "page": 82,
    },
    "T": {
        "divisions": "97 - 98",
        "description": (
            "Activities of households as employers; undifferentiated goods - and "
            "services - producing activities of households for own use"
        ),
        "page": 151,
    },
}


def load_source_text() -> str:
    if SOURCE_PATH.exists():
        return SOURCE_PATH.read_text(encoding="utf-8")

    for transcript_path in TRANSCRIPT_CANDIDATES:
        if not transcript_path.exists():
            continue
        with transcript_path.open(encoding="utf-8") as handle:
            for line in handle:
                payload = json.loads(line)
                if payload.get("role") != "user":
                    continue
                for part in payload.get("message", {}).get("content", []):
                    text = part.get("text", "")
                    if part.get("type") == "text" and "INTERNATIONAL STANDARD INDUSTRIAL" in text:
                        SOURCE_PATH.parent.mkdir(parents=True, exist_ok=True)
                        SOURCE_PATH.write_text(text, encoding="utf-8")
                        return text

    raise FileNotFoundError(
        f"ISIC source not found. Place text at {SOURCE_PATH} or keep the chat transcript available."
    )


def should_skip(line: str) -> bool:
    if not line:
        return True
    if PAGE_MARKER_RE.match(line):
        return True
    if HEADER_RE.match(line):
        return True
    if any(line.startswith(prefix) for prefix in SKIP_PREFIXES):
        return True
    if line in {"Code Description", "M PROFESSIONAL, SCIENTIFIC AND TECHNICAL ACTIVITIES"}:
        return False
    return False


def parse_sections(lines: list[str]) -> list[dict]:
    sections: list[dict] = []
    in_table = False
    for line in lines:
        if line.startswith("Section Division Description Page"):
            in_table = True
            continue
        if not in_table:
            continue
        if line.startswith("INTERNATIONAL STANDARD INDUSTRIAL CLASSIFICATION"):
            break
        match = re.match(r"^([A-U])\s+([\d\s\-]+|)\s*(.+?)\s+(\d+)$", line)
        if match:
            section_code = match.group(1)
            divisions = (match.group(2) or "").strip()
            description = match.group(3).strip()
            page = int(match.group(4))
            if section_code == "E" and not description:
                divisions = "36 - 39"
            elif section_code == "T" and not description:
                divisions = "97 - 98"
            sections.append(
                {
                    "section": section_code,
                    "divisions": divisions,
                    "description": description,
                    "page": page,
                }
            )
            continue
        continue
    for section in sections:
        override = BROAD_STRUCTURE_OVERRIDES.get(section["section"])
        if override:
            section.update(override)
    return sections


def parse_entries(lines: list[str]) -> tuple[list[dict], list[dict]]:
    sections: list[dict] = []
    entries: list[dict] = []
    current_section = ""
    current_division = ""
    current_group = ""
    current_class = ""
    in_body = False

    for raw in lines:
        line = raw.strip()
        if line == "INTERNATIONAL STANDARD INDUSTRIAL CLASSIFICATION (ISIC)":
            in_body = True
            continue
        if not in_body or should_skip(line):
            continue

        section_match = SECTION_LINE_RE.match(line)
        if section_match and section_match.group(1).isalpha() and len(section_match.group(2)) > 8:
            current_section = section_match.group(1)
            sections.append(
                {
                    "section": current_section,
                    "title": section_match.group(2).strip(),
                }
            )
            current_division = ""
            current_group = ""
            current_class = ""
            continue

        division_match = DIVISION_LINE_RE.match(line)
        if division_match and not division_match.group(2)[0].isdigit():
            current_division = division_match.group(1)
            current_group = ""
            current_class = ""
            entries.append(
                {
                    "code": current_division,
                    "level": "division",
                    "description": division_match.group(2).strip(),
                    "section": current_section,
                    "division": current_division,
                    "group": "",
                    "class": "",
                }
            )
            continue

        group_match = GROUP_LINE_RE.match(line)
        if group_match and len(group_match.group(1)) == 3:
            current_group = group_match.group(1)
            current_class = ""
            entries.append(
                {
                    "code": current_group,
                    "level": "group",
                    "description": group_match.group(2).strip(),
                    "section": current_section,
                    "division": current_division or current_group[:2],
                    "group": current_group,
                    "class": "",
                }
            )
            continue

        class_match = CLASS_LINE_RE.match(line)
        if class_match and len(class_match.group(1)) == 4:
            code = class_match.group(1)
            description = class_match.group(2).strip()
            if description[:1].islower():
                entries.append(
                    {
                        "code": code,
                        "level": "activity",
                        "description": description,
                        "section": current_section,
                        "division": current_division or code[:2],
                        "group": current_group or code[:3],
                        "class": current_class or code,
                    }
                )
                continue

            current_class = code
            if not current_group:
                current_group = code[:3]
            if not current_division:
                current_division = code[:2]
            entries.append(
                {
                    "code": code,
                    "level": "class",
                    "description": description,
                    "section": current_section,
                    "division": current_division,
                    "group": current_group,
                    "class": current_class,
                }
            )
            continue

    return sections, entries


def build_payload(source_text: str) -> dict:
    lines = [line.rstrip() for line in source_text.splitlines()]
    broad_sections = parse_sections(lines)
    body_sections, entries = parse_entries(lines)

    # De-duplicate class/division entries while keeping activities.
    seen = set()
    unique_entries = []
    for entry in entries:
        key = (entry["code"], entry["level"], entry["description"].lower())
        if key in seen:
            continue
        seen.add(key)
        unique_entries.append(entry)

    unique_entries.sort(key=lambda item: (item["code"], item["level"], item["description"]))

    return {
        "meta": {
            "title": "International Standard Industrial Classification (ISIC)",
            "publisher": "Ghana Statistical Service",
            "published": "September 2010",
            "country": "Ghana",
        },
        "broad_structure": broad_sections,
        "sections": body_sections,
        "entries": unique_entries,
        "entry_count": len(unique_entries),
    }


def main() -> None:
    source_text = load_source_text()
    payload = build_payload(source_text)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH}")
    print(f"Sections: {len(payload['sections'])}")
    print(f"Entries: {payload['entry_count']}")


if __name__ == "__main__":
    main()
