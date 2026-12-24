from glasshouse import ledger
from glasshouse.entities import normalize_name, upsert_entity


def test_normalize_strips_legal_suffixes():
    assert normalize_name("Goldman Sachs Group Inc.") == "goldman sachs"
    assert normalize_name("BP p.l.c.") == "bp"
    assert normalize_name("3M Co") == "3m"


def test_normalize_keeps_descriptive_words_to_avoid_collisions():
    # Descriptive words are part of the name — stripping them collapsed DISTINCT
    # companies and caused false joins (audit 2026-06-28). They must be kept.
    assert normalize_name("Pineapple Energy Inc.") == "pineapple energy"   # not "pineapple"
    assert normalize_name("Acme Technologies Inc.") == "acme technologies"
    assert normalize_name("Acme Solutions LLC") == "acme solutions"
    # …so distinct companies don't normalize to the same key:
    assert normalize_name("Acme Energy Inc.") != normalize_name("Acme Inc.")


def test_normalize_joins_acronyms_instead_of_dropping_them():
    # Single-letter tokens were dropped, collapsing "S&P Global" and "A.C.S.
    # Global" both to "global" (audit 2026-06-28). Acronyms must JOIN, not vanish.
    assert normalize_name("S&P Global Inc.") == "sp global"
    assert normalize_name("A.C.S. Global BV") == "acs global"
    assert normalize_name("S&P Global Inc.") != normalize_name("A.C.S. Global BV")
    assert normalize_name("BP p.l.c.") == "bp"   # legal suffix still stripped


# ── Mutation-testing gaps (scripts/mutate.sh entities) ──────────────────────



def test_single_letter_tokens_are_dropped_digits_kept():
    assert normalize_name("Berkshire Hathaway B") == "berkshire hathaway"
    assert normalize_name("Fund 2 X") == "fund 2"
    assert normalize_name("38141G104") == "38141g104"  # CUSIP keys are lower-case too


def _entities_db(tmp_path):
    c = ledger.connect(tmp_path / "e.db")
    a = upsert_entity(c, "Alpha Widgets Inc", cik="0000123", lei="LEI-A", cusips=["38141g104"])
    b = upsert_entity(c, "Beta Gadgets PLC", cik="456", lei="LEI-B")
    return c, a, b


def test_upsert_entity_normalises_keys_and_never_blanks_them(tmp_path):
    c, a, b = _entities_db(tmp_path)
    row = c.execute("SELECT * FROM entities WHERE id = ?", (a,)).fetchone()
    assert (row["normalized_name"], row["cik"], row["lei"]) == ("alpha widgets", "123", "LEI-A")
    assert c.execute("SELECT entity_id FROM entity_cusips WHERE cusip = '38141G104'"
                     ).fetchone()[0] == a
    # Re-upsert without keys keeps them; with new keys replaces them; same id.
    assert upsert_entity(c, "Alpha Widgets Inc") == a
    row = c.execute("SELECT cik, lei FROM entities WHERE id = ?", (a,)).fetchone()
    assert (row["cik"], row["lei"]) == ("123", "LEI-A")
    assert upsert_entity(c, "Alpha Widgets Inc", cik="0789", lei="LEI-Z") == a
    row = c.execute("SELECT cik, lei FROM entities WHERE id = ?", (a,)).fetchone()
    assert (row["cik"], row["lei"]) == ("789", "LEI-Z")
    assert b != a
