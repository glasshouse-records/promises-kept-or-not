from glasshouse.entities import fuzzy_match, normalize_name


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


def test_exact_normalized_match():
    matched, score = fuzzy_match("Goldman Sachs Group Inc.", "goldman sachs")
    assert matched and score == 1.0


def test_false_positive_classes_rejected():
    # The classic substring-match failure modes must stay dead.
    assert fuzzy_match("Apple Hospitality REIT Inc", "Apple Inc")[0] is False
    assert fuzzy_match("BAE Systems", "AES Corp")[0] is False
    assert fuzzy_match("General Electric", "GE Healthcare")[0] is False


def test_token_subsequence_with_length_guard():
    matched, score = fuzzy_match("Smith & Wesson Brands", "smith & wesson")
    assert matched and score >= 0.85
    # length-ratio guard: "bp" must not match a long unrelated name
    assert fuzzy_match("bp", "british petroleum exploration ltd")[0] is False


def test_cusips_never_fuzzy_match_names():
    matched, _ = fuzzy_match("68389X105", "Oracle Corp")
    assert matched is False
    matched, _ = fuzzy_match("68389X105", "68389X105")
    assert matched is True


# ── Mutation-testing gaps (scripts/mutate.sh entities) ──────────────────────

from glasshouse import ledger  # noqa: E402
from glasshouse.entities import (  # noqa: E402
    FINDING_THRESHOLD,
    best_match,
    jaccard_similarity,
    resolve,
    upsert_entity,
)


def test_a_cusip_never_name_matches_a_name_that_contains_it():
    """The CUSIP guard must fire when EITHER side is a CUSIP (an `and` let a
    CUSIP join a name at 0.85 via the token-subsequence branch), and must
    recognise lettered CUSIPs (checking a lower-cased CUSIP lets it reach the
    name path, where it normalises equal to "38141G104 Group" at 1.0)."""
    assert fuzzy_match("38141G104", "38141G104 Group") == (False, 0.0)
    assert fuzzy_match("38141G104 Group", "38141G104") == (False, 0.0)
    # Equal CUSIPs match but carry score 0.0: a CUSIP string never clears a
    # name threshold in resolve()/best_match(); CUSIP joins go via entity_cusips.
    assert fuzzy_match("38141g104", "38141G104") == (True, 0.0)


def test_empty_names_never_match_and_score_zero():
    assert fuzzy_match("", "Acme Widgets") == (False, 0.0)
    assert fuzzy_match("Acme Widgets", "") == (False, 0.0)
    # Names made only of stop words / legal suffixes carry no tokens.
    assert jaccard_similarity("Inc", "Corp") == 0.0
    assert jaccard_similarity("", "Acme") == 0.0


def test_length_ratio_and_jaccard_boundaries_are_inclusive():
    # 1 token vs 2: ratio 0.5, subsequence -> 0.85 either way round.
    assert fuzzy_match("Acmeco", "Acmeco Widgets") == (True, 0.85)
    assert fuzzy_match("Acmeco Widgets", "Acmeco") == (True, 0.85)
    # 2 tokens vs 5: ratio exactly 0.40 is accepted ("ratio >= 0.40").
    assert fuzzy_match("Acmeco Widgets", "Acmeco Widgets North South East") == (True, 0.85)
    # Jaccard path, default threshold 0.55: 3 shared of 5 -> 0.6 accepted.
    assert fuzzy_match("alpha beta gamma delta", "alpha beta gamma epsilon") == (True, 0.6)
    # Jaccard exactly at the threshold is accepted ("j >= threshold").
    assert fuzzy_match("alpha beta gamma", "alpha beta delta", threshold=0.5) == (True, 0.5)
    assert fuzzy_match("alpha beta gamma", "alpha beta delta")[0] is False


def test_punctuation_splits_tokens_like_whitespace():
    assert jaccard_similarity("Johnson-Johnson Pharma", "johnson johnson pharma") == 1.0


def test_single_letter_tokens_are_dropped_digits_kept():
    assert normalize_name("Berkshire Hathaway B") == "berkshire hathaway"
    assert normalize_name("Fund 2 X") == "fund 2"
    assert normalize_name("38141G104") == "38141g104"  # CUSIP keys are lower-case too


def test_best_match_picks_highest_score_and_none_when_nothing_matches():
    assert best_match("Acmeco Widgets", ["Zeta Corp", "Acmeco Widgets Global",
                                         "Acmeco Widgets Inc"]) == ("Acmeco Widgets Inc", 1.0)
    # equal scores: the first candidate is kept
    assert best_match("Acmeco", ["Acmeco Red", "Acmeco Blue"]) == ("Acmeco Red", 0.85)
    assert best_match("Acmeco", ["Zeta Corp"]) is None
    assert best_match("alpha beta gamma", ["alpha beta delta"], threshold=0.5) == (
        "alpha beta delta", 0.5)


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


def test_resolve_key_priority_cusip_lei_cik_then_name(tmp_path):
    c, a, b = _entities_db(tmp_path)
    # Every exact key resolves, CUSIP case-insensitively and CIK zero-padded.
    assert resolve(c, cusip="38141g104")["id"] == a
    assert resolve(c, lei="LEI-B")["id"] == b
    assert resolve(c, cik="0000456")["id"] == b
    assert resolve(c, name="Alpha Widgets Corporation")["id"] == a  # normalised exact
    # Priority: a CUSIP hit wins over conflicting LEI/CIK/name; misses fall through.
    assert resolve(c, cusip="38141G104", lei="LEI-B", cik="456", name="Beta Gadgets")["id"] == a
    assert resolve(c, cusip="NOPE00000", lei="LEI-B", cik="123")["id"] == b
    assert resolve(c, lei="nope", cik="123", name="Beta Gadgets")["id"] == a
    assert resolve(c, cik="999", name="Beta Gadgets")["id"] == b
    assert resolve(c, cusip="NOPE00000", lei="nope", cik="999") is None
    assert resolve(c) is None
    # Exact-key hits are deterministic and not logged.
    assert c.execute("SELECT COUNT(*) FROM match_log").fetchone()[0] == 0


def test_resolve_fuzzy_needs_the_finding_threshold_and_logs_every_attempt(tmp_path):
    c, a, b = _entities_db(tmp_path)
    assert FINDING_THRESHOLD == 0.85
    # Token subsequence (0.85) clears the finding threshold.
    assert resolve(c, name="Alpha Widgets Global Holdings")["id"] == a
    log = c.execute("SELECT query, candidate, method, score, accepted FROM match_log"
                    ).fetchall()
    assert [tuple(r) for r in log] == [
        ("Alpha Widgets Global Holdings", "Alpha Widgets Inc", "fuzzy", 0.85, 1)]
    c.execute("DELETE FROM match_log")
    # Jaccard 0.6 matches at the default 0.55 but NOT at the finding threshold:
    # rejected, and the rejection is logged.
    upsert_entity(c, "alpha beta gamma delta")
    assert resolve(c, name="alpha beta gamma epsilon") is None
    log = [tuple(r) for r in c.execute(
        "SELECT candidate, score, accepted FROM match_log").fetchall()]
    assert log == [("alpha beta gamma delta", 0.6, 0)]
    c.execute("DELETE FROM match_log")
    # A non-match scoring above 0.4 is logged; at or below 0.4 it is not.
    assert resolve(c, name="alpha beta zeta") is None          # j = 2/5 = 0.4
    assert c.execute("SELECT COUNT(*) FROM match_log").fetchone()[0] == 0
    assert resolve(c, name="alpha beta gamma zeta omega") is None  # j = 3/6 = 0.5
    assert [tuple(r) for r in c.execute(
        "SELECT candidate, score, accepted FROM match_log").fetchall()] == [
        ("alpha beta gamma delta", 0.5, 0)]
    # Matching at a lowered threshold is accepted and logged as accepted.
    c.execute("DELETE FROM match_log")
    assert resolve(c, name="alpha beta gamma epsilon", threshold=0.55)["canonical_name"] == (
        "alpha beta gamma delta")
    assert c.execute("SELECT accepted FROM match_log").fetchone()[0] == 1


def test_resolve_fuzzy_returns_the_best_scoring_candidate(tmp_path):
    c = ledger.connect(tmp_path / "e.db")
    upsert_entity(c, "alpha beta gamma delta")        # 3/5 = 0.6 vs query below
    best = upsert_entity(c, "alpha beta gamma epsilon zeta")  # subsequence 0.85
    got = resolve(c, name="alpha beta gamma epsilon", threshold=0.55)
    assert got["id"] == best


def test_a_name_of_only_stop_words_never_joins_anything():
    """'Inc' has no tokens; an empty token set is a subset of every name, so
    the length-ratio guard (0.0 for an empty side) is all that stops it."""
    assert fuzzy_match("The Inc", "Acme Widgets Inc") == (False, 0.0)
    assert fuzzy_match("Acme Widgets Inc", "Holdings Corp") == (False, 0.0)


def test_best_match_default_threshold_is_the_exploration_one():
    assert best_match("alpha beta gamma delta", ["alpha beta gamma epsilon"]) == (
        "alpha beta gamma epsilon", 0.6)


def test_resolve_applies_its_threshold_to_every_fuzzy_branch(tmp_path):
    """fuzzy_match returns 0.85 for a token subsequence whatever the threshold;
    resolve's own `score >= threshold` is what rejects it under a stricter one.
    A looser threshold must reach fuzzy_match too."""
    c, a, _b = _entities_db(tmp_path)
    assert resolve(c, name="Alpha Widgets Global Holdings", threshold=0.9) is None
    assert c.execute("SELECT score, accepted FROM match_log").fetchall()[0][:] == (0.85, 0)
    upsert_entity(c, "zeta beta")
    assert resolve(c, name="zeta gamma", threshold=0.3)["canonical_name"] == "zeta beta"


def test_match_log_timestamps_are_utc(tmp_path):
    c, _a, _b = _entities_db(tmp_path)
    resolve(c, name="Alpha Widgets Global Holdings")
    assert c.execute("SELECT ts FROM match_log").fetchone()[0].endswith("+00:00")


def test_a_name_two_entities_match_equally_well_resolves_to_neither(tmp_path):
    """Found 2026-12-04 by mutation testing (`score > best` vs `>=` survived):
    on a tie the first entity in table order won. Two equally good candidates
    are an ambiguity, and precision beats recall: no join, and the match log
    records no accepted join."""
    c = ledger.connect(tmp_path / "e.db")
    upsert_entity(c, "Acme Widgets Europe")
    upsert_entity(c, "Acme Widgets Asia")
    assert resolve(c, name="Acme Widgets") is None            # 0.85 each: ambiguous
    log = sorted(tuple(r) for r in c.execute("SELECT candidate, score, accepted FROM match_log"))
    assert log == [("Acme Widgets Asia", 0.85, 0), ("Acme Widgets Europe", 0.85, 0)]
    # a strictly better candidate still wins, and only it is logged as accepted
    c.execute("DELETE FROM match_log")
    upsert_entity(c, "Zeta Beta Gamma Delta Epsilon")       # token subsequence: 0.85
    upsert_entity(c, "Zeta Beta Gamma Omega")                # Jaccard 3/5 = 0.6
    got = resolve(c, name="Zeta Beta Gamma Delta")
    assert got["canonical_name"] == "Zeta Beta Gamma Delta Epsilon"
    log = sorted(tuple(r) for r in c.execute("SELECT candidate, score, accepted FROM match_log"))
    assert log == [("Zeta Beta Gamma Delta Epsilon", 0.85, 1), ("Zeta Beta Gamma Omega", 0.6, 0)]
