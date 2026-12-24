"""Entity resolution — a first-class module.

Join keys in strict priority order: CUSIP → LEI → CIK → guarded fuzzy name
match. Precision over recall: a false accusation is fatal, a missed match is
Tuesday. Every fuzzy match (accepted or not) is logged to match_log.

The fuzzy matcher is adapted from the predecessor project's production
matcher (token-set similarity, legal-suffix stripping, length-ratio guard),
re-verified by this repo's test suite.
"""

from __future__ import annotations

import re
import sqlite3

# Threshold for any fuzzy join used in a finding (stricter than exploration).
FINDING_THRESHOLD = 0.85

# Legal suffixes stripped entirely so "BP plc" / "BP p.l.c." normalise to "bp".
# ONLY true legal-form suffixes. Descriptive words (energy, technologies,
# solutions, international, brands, industries…) were removed 2026-06-28: they
# are part of a company's actual name, and stripping them collapses DISTINCT
# companies ("Pineapple Energy" → "pineapple"), causing false name-joins.
# fuzzy_match's token-subsequence logic still handles legitimate abbreviations.
_LEGAL_SUFFIX_TOKENS: frozenset[str] = frozenset({
    "inc", "incorporated", "corp", "corporation", "co", "company",
    "ltd", "limited", "llc", "lp", "llp", "plc",
    "holdings", "holding", "hldgs", "hldg",
    "group", "grp",
    "ag", "sa", "spa", "nv", "bv", "ab", "oy", "se",
    "pjsc", "ojsc", "zao", "oao",
    "gmbh", "kg", "ky",
})

_STOP_TOKENS: frozenset[str] = frozenset({
    "the", "and", "of", "for", "a", "an", "in", "at",
}) | _LEGAL_SUFFIX_TOKENS

_PUNCT_RE = re.compile(r"[^a-z0-9\s]")

# Real CUSIPs: exactly 9 alphanumeric chars with at least one digit.
_CUSIP_RE = re.compile(r"^(?=[A-Z0-9]{9}$)(?=[^0-9]*[0-9]).*$")


def normalize_name(name: str) -> str:
    """Lower-case, strip punctuation and legal suffixes. Stable join key.

    "Goldman Sachs Group Inc." → "goldman sachs"; "BP p.l.c." → "bp".
    """
    stripped = name.strip()
    if _CUSIP_RE.match(stripped.upper()):
        return stripped.lower()
    lower = stripped.lower()
    # Delete intra-word punctuation so acronyms JOIN ("s&p"→"sp", "p.l.c."→"plc",
    # "a.c.s."→"acs") instead of splitting into single chars that get dropped —
    # which collapsed "S&P Global" and "A.C.S. Global" both to "global".
    lower = re.sub(r"[.&'’]", "", lower)
    lower = _PUNCT_RE.sub(" ", lower)
    tokens = [
        t for t in lower.split()
        if t and t not in _STOP_TOKENS and (len(t) > 1 or t.isdigit())
    ]
    return " ".join(tokens)


def upsert_entity(conn: sqlite3.Connection, canonical_name: str, *,
                  cik: str = "", lei: str = "", cusips: list[str] | None = None) -> int:
    norm = normalize_name(canonical_name)
    conn.execute(
        "INSERT INTO entities (canonical_name, normalized_name, cik, lei) VALUES (?,?,?,?) "
        "ON CONFLICT(canonical_name) DO UPDATE SET "
        "cik = CASE WHEN excluded.cik != '' THEN excluded.cik ELSE entities.cik END, "
        "lei = CASE WHEN excluded.lei != '' THEN excluded.lei ELSE entities.lei END",
        (canonical_name, norm, cik.lstrip("0") if cik else "", lei),
    )
    row = conn.execute("SELECT id FROM entities WHERE canonical_name = ?", (canonical_name,)).fetchone()
    entity_id = row["id"]
    for cusip in cusips or []:
        conn.execute(
            "INSERT OR IGNORE INTO entity_cusips (cusip, entity_id) VALUES (?,?)",
            (cusip.upper(), entity_id),
        )
    return entity_id
