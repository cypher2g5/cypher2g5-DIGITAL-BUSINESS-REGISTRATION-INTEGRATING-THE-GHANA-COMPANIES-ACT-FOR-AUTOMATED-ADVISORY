"""Company-name uniqueness + phonetic ("sounds-like") matching.

Used to stop a new business being registered with a name that is identical to,
or pronounced the same as, an existing one (e.g. "MetaScholar" vs "Metasqolar").

Dependency-free on purpose: we normalise a name to a canonical *core* (lower-case,
punctuation and common business words removed) and to a *phonetic key* (a rough
pronunciation skeleton). Two names clash when their cores match (same name) or
their phonetic keys match (same pronunciation).
"""

from __future__ import annotations

import re

# Words that carry no distinguishing weight in a business name. Stripping them
# means "MetaScholar Ltd" and "Meta Scholar Company" reduce to the same core.
SUFFIX_WORDS = {
    "ltd", "limited", "co", "company", "companies", "plc", "llc", "llp", "inc",
    "incorporated", "corp", "corporation", "enterprise", "enterprises",
    "venture", "ventures", "group", "holdings", "holding", "service", "services",
    "consult", "consulting", "consultancy", "agency", "agencies", "trading",
    "industries", "industry", "international", "intl", "global", "gh", "ghana",
    "and", "the", "of", "for", "plbg", "ord",
}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")

# Multi-letter sound groups, folded before single letters. Order matters
# (longer / more specific first) so e.g. "sch" is handled before "ch".
_DIGRAPHS = (
    ("sch", "sk"), ("tch", "k"), ("ph", "f"), ("gh", "g"), ("ck", "k"),
    ("wr", "r"), ("wh", "w"), ("kn", "n"), ("gn", "n"), ("pn", "n"),
    ("qu", "kw"), ("th", "t"), ("sh", "s"), ("ch", "k"),
)

_VOWELS = set("aeiouy")


def normalized_core(name: str) -> str:
    """Lower-case the name, drop punctuation and business filler words, and join
    the remaining tokens — the canonical form used for *same name* comparison."""
    text = (name or "").strip().lower()
    text = _NON_ALNUM.sub(" ", text)
    tokens = [tok for tok in text.split() if tok and tok not in SUFFIX_WORDS]
    return "".join(tokens)


def phonetic_key(name: str) -> str:
    """Reduce a name to a rough pronunciation skeleton.

    Sound-alike letters/groups are folded (q->k, ph->f, sch->sk, z->s ...),
    every vowel collapses to a single placeholder, and runs of the same symbol
    are squeezed. "metascholar" and "metasqolar" both yield the same key.
    """
    core = normalized_core(name)
    if not core:
        return ""

    for group, repl in _DIGRAPHS:
        core = core.replace(group, repl)

    out: list[str] = []
    length = len(core)
    for i, ch in enumerate(core):
        if ch == "q":
            out.append("k")
        elif ch == "x":
            out.append("k")
            out.append("s")
        elif ch == "z":
            out.append("s")
        elif ch == "c":
            nxt = core[i + 1] if i + 1 < length else ""
            out.append("s" if nxt in "eiy" else "k")
        elif ch in _VOWELS:
            out.append("a")  # all vowels (incl. y) -> single placeholder
        else:
            out.append(ch)

    # Collapse consecutive duplicate symbols ("aa" -> "a", "ll" -> "l").
    collapsed: list[str] = []
    for ch in out:
        if not collapsed or collapsed[-1] != ch:
            collapsed.append(ch)
    return "".join(collapsed)


def build_name_index(names) -> list[tuple[str, str, str]]:
    """Pre-compute (original, core, phonetic_key) for a set of existing names,
    skipping blanks and duplicate cores so each real name appears once."""
    index: list[tuple[str, str, str]] = []
    seen_cores: set[str] = set()
    for name in names or []:
        core = normalized_core(name)
        if not core or core in seen_cores:
            continue
        seen_cores.add(core)
        index.append((str(name).strip(), core, phonetic_key(name)))
    return index


def find_conflict(proposed: str, index, *, ignore_core: str | None = None) -> dict | None:
    """Return the first clashing existing name for ``proposed``, or ``None``.

    ``ignore_core`` lets a record skip matching itself (e.g. when editing an
    existing application keeps its own name). Identical-name matches take
    priority over pronunciation matches.
    """
    p_core = normalized_core(proposed)
    if not p_core:
        return None
    p_key = phonetic_key(proposed)

    pronunciation_hit: dict | None = None
    for original, core, key in index:
        if ignore_core and core == ignore_core:
            continue
        if core == p_core:
            return {"name": original, "reason": "identical"}
        if pronunciation_hit is None and key and key == p_key:
            pronunciation_hit = {"name": original, "reason": "pronunciation"}
    return pronunciation_hit


def find_name_conflict(proposed: str, existing_names) -> dict | None:
    """Convenience wrapper: build an index from ``existing_names`` then match."""
    return find_conflict(proposed, build_name_index(existing_names))
