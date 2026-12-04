"""Engine rate and identity functions, hardened from `scripts/mutate.sh engine-rates`.

Each test pins a rule METHODOLOGY.md or the function's docstring states; the
surviving mutants they kill are listed in docs/WORKFLOW.md (mutation testing)."""

from __future__ import annotations

from glasshouse import engine
from glasshouse.engine import position_from_shares


def test_a_minority_of_exactly_five_percent_is_a_split():
    """METHODOLOGY.md: "the minority side must carry at least 5% of shares voted
    before the position is SPLIT". At exactly 5% the code said FOR / AGAINST
    (mutants `>` / `<` at the boundary survived and were the published rule)."""
    assert position_from_shares(95, 5, 0) == "SPLIT"
    assert position_from_shares(5, 95, 0) == "SPLIT"
    assert position_from_shares(19, 1, 0) == "SPLIT"           # 1/20, line-weighted too
    assert position_from_shares(95.1, 4.9, 0) == "FOR"
    assert position_from_shares(4.9, 95.1, 0) == "AGAINST"
    assert position_from_shares(100, 0, 3) == "FOR"
    assert position_from_shares(0, 0, 2) == "ABSTAIN"
    assert position_from_shares(0, 0, 0) == "NONE"


# ── _tally: the support rate every rate tool reports ─────────────────────────

def test_tally_counts_every_position_and_the_support_rate_is_for_over_decided():
    rows = [{"position": p, "n": n, "weight_basis": "shares"} for p, n in (
        ("FOR", 2), ("AGAINST", 1), ("SPLIT", 4), ("ABSTAIN", 5), ("NONE", 6), ("MIXED", 7))]
    assert engine.Engine._tally(rows) == {
        "proposals": 25, "for": 2, "against": 1, "split": 4, "abstain": 5, "none": 6,
        "mixed": 7, "support_rate": 0.6667}
    assert engine.Engine._tally(rows[2:])["support_rate"] is None    # nothing decided


# ── _series_position: one fund series' vote ─────────────────────────────────

def _lines(*spec):
    return [{"how_voted": hv, "shares": sh} for hv, sh in spec]


def test_series_position_by_shares_then_lines_withhold_is_against():
    sp = engine._series_position
    assert sp(_lines(("Withhold", 10))) == "AGAINST"
    assert sp(_lines(("withhold", None), ("FOR", None))) == "SPLIT"
    # share-weighted whenever any shares were filed, even fractional ones
    assert sp(_lines(("FOR", 0.6), ("AGAINST", 0.01))) == "FOR"
    # lines with no share count carry no shares, never one share each
    assert sp(_lines(*[("FOR", None)] * 19, ("AGAINST", 1))) == "AGAINST"
    # line-weighted when no shares at all: each line counts once
    assert sp(_lines(("FOR", None), *[("AGAINST", None)] * 30)) == "AGAINST"
    assert sp(_lines(*[("FOR", None)] * 30, ("AGAINST", None))) == "FOR"
    assert sp(_lines(("ABSTAIN", 5), (None, None))) == "OTHER"
    assert sp([]) == "OTHER"


# ── identity keys: two items must never share one ──────────────────────────

def _prop(**kw):
    r = {"proposal_id": 1, "institution_id": "acme", "adviser": None, "cusip": "000111222",
         "issuer_name": "Acme Corp", "meeting_date": "2025-05-01",
         "description": "Elect Jane Doe", "weight_basis": "shares", "ballot_key": "k",
         "position": "FOR", "mgmt_rec": "FOR"}
    r.update(kw)
    return r


def test_proposal_key_without_a_cusip_keeps_issuers_and_wordings_apart():
    pk = engine.proposal_key
    a = _prop(cusip="", issuer_name="Acme Corp")
    assert pk(a) == ("ACME CORP", "2025-05-01", "elect jane doe")
    assert pk(a) != pk(_prop(cusip="", issuer_name="Beta Corp"))
    assert pk(a) != pk(_prop(cusip="", description="Elect John Roe"))
    assert pk(_prop(cusip=None, issuer_name=None)) == ("", "2025-05-01", "elect jane doe")


def test_share_class_key_collapses_only_complete_rows_with_a_real_cusip():
    sk = engine.share_class_key
    full = sk(_prop(cusip="00011122"))                        # 8 characters is enough
    assert full == ("acme", None, "000111", "acme corp", "2025-05-01", "elect jane doe")
    assert sk(_prop(cusip="0001112")) == ("single", 1)        # 7 is not
    for missing in ({"issuer_name": ""}, {"description": ""}, {"meeting_date": ""},
                    {"weight_basis": "lines"}):
        assert sk(_prop(**missing)) == ("single", 1), missing


def test_ballot_key_without_a_cusip_uses_the_issuer_name():
    bk = engine._ballot_key
    a = bk("", "Acme, Inc.", "2025-05-01", "Elect Jane Doe")
    assert a == bk(None, "ACME INC", "2025-05-01", "Elect Jane Doe")   # punctuation, case
    assert a.startswith("acmeinc|2025-05-01|")
    assert a != bk("", "Beta Corp", "2025-05-01", "Elect Jane Doe")
    assert bk("", "", "2025-05-01", "x") != bk("", "Acme", "2025-05-01", "x")
    assert bk(" 000111222 ", "Acme", "d", "x").startswith("000111222|")


# ── _merge_ballot_keys: wording variants join, different items never do ─────

BASE = ("shareholder proposal requesting independent board chair separate from chief executive "
        "officer role effective immediately policy")


def _item(key, desc, date="2025-05-01", who="ACME", owners=("a",), rollback=False):
    return {"key": key, "who": who, "date": date, "tokens": engine._ballot_tokens(desc),
            "rollback": rollback, "owners": set(owners)}


def test_merge_boundaries_are_inclusive_and_never_chain_through_a_gap():
    m = engine._merge_ballot_keys
    assert len(engine._ballot_tokens(BASE)) >= engine.BALLOT_MIN_SHARED
    # exactly BALLOT_DAYS apart still merges; one day more does not
    assert m([_item("k1", BASE), _item("k2", BASE + " annually", "2025-05-08", owners="b")]
             )["k2"] == "k1"
    assert m([_item("k1", BASE), _item("k2", BASE + " annually", "2025-05-09", owners="b")]
             )["k2"] == "k2"
    # a three-letter alphabetic extra word is a variant; two extra words, a number,
    # or a two-letter fragment are not
    for extra, merged in ((" esg", True), (" annual meeting", False), (" 2025", False),
                          (" nd", False)):
        got = m([_item("k1", BASE), _item("k2", BASE + extra, owners="b")])["k2"]
        assert (got == "k1") is merged, extra


def test_merge_needs_seven_shared_words_exactly_at_the_boundary():
    seven = "alpha bravo charlie delta echo foxtrot golf"
    assert len(engine._ballot_tokens(seven)) == engine.BALLOT_MIN_SHARED == 7
    m = engine._merge_ballot_keys
    assert m([_item("k1", seven), _item("k2", seven + " hotel", owners="b")])["k2"] == "k1"
    six = "alpha bravo charlie delta echo foxtrot"
    assert m([_item("k1", six), _item("k2", six + " hotel", owners="b")])["k2"] == "k2"


def test_items_with_no_company_never_merge():
    m = engine._merge_ballot_keys
    got = m([_item("k1", BASE, who=""), _item("k2", BASE + " annually", who="", owners="b")])
    assert got == {"k1": "k1", "k2": "k2"}


def test_a_rejected_comparison_still_leaves_the_item_a_cluster_of_its_own():
    """k0 sorts first but cannot take k1 (date, too few words, or a shared
    manager); k1 must then start its own cluster so k2, its variant, joins it."""
    m = engine._merge_ballot_keys
    for k0 in (_item("k0", BASE, date="2025-01-01"),           # too far apart
               _item("k0", "elect jane doe director"),        # too few shared words
               _item("k0", BASE + " annually", owners="b")):  # a manager filed both
        got = m([k0, _item("k1", BASE, owners="b"), _item("k2", BASE + " esg", owners="c")])
        assert got["k2"] == "k1", k0
    # a cluster of three: every member is checked for a shared manager
    got = m([_item("k1", BASE), _item("k2", BASE + " esg", owners="b"),
             _item("k3", BASE + " fit", owners="c")])
    assert got == {"k1": "k1", "k2": "k1", "k3": "k1"}


# ── collapse_ballots: representative row and MIXED ──────────────────────────

def test_collapse_prefers_the_most_shared_class_and_marks_mixed():
    rows = [_prop(proposal_id=1, cusip="000111222", ballot_key="rare", mgmt_rec="FOR"),
            _prop(proposal_id=2, cusip="000111333", ballot_key="common", mgmt_rec="AGAINST",
                  position="AGAINST")]
    (b,) = engine.collapse_ballots(rows, prefer={"common": 5, "rare": 1})
    assert b["row"]["proposal_id"] == 2
    assert (b["n_rows"], b["position"], b["mgmt_rec"]) == (2, "MIXED", "MIXED")
    (b,) = engine.collapse_ballots(rows)                       # no preference: lowest id
    assert b["row"]["proposal_id"] == 1
    (b,) = engine.collapse_ballots(rows, prefer={"rare": 1})   # unknown keys count 0
    assert b["row"]["proposal_id"] == 1


# ── _peer_median: the target never counts as its own peer ───────────────────

class _Stub:
    def __init__(self):
        import sqlite3
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE registrants (institution_id, adviser, rules)")


def _rate(r, n=40):
    return {"support_rate": r, "shared_proposals": n}


def test_peer_median_excludes_the_target_and_rounds_to_four_places():
    # other/SLEEVE is the target's own adviser filed under another institution: same firm
    table = {"target": _rate(0.9), "target/SLEEVE": _rate(0.8), "other/SLEEVE": _rate(0.7),
             "p1": _rate(0.11111),
             "p2": _rate(0.2), "p3": _rate(0.33333), "small": _rate(0.99, n=29),
             "p4/UNRESOLVED": _rate(0.99), "none": _rate(None)}
    got = engine.Engine._peer_median(_Stub(), table, "target")
    assert (got["rate"], got["n_peers"], got["peers"]) == (0.2, 3, ["p1", "p2", "p3"])
    got = engine.Engine._peer_median(_Stub(), {"p1": _rate(0.11111), "p2": _rate(0.22222)},
                                     None)
    assert got["rate"] == 0.1667


def test_peer_median_keeps_one_entity_per_firm_the_one_with_most_overlap():
    table = {"x/HARRIS": _rate(0.1, n=50), "y/HARRIS": _rate(0.9, n=60), "z": _rate(0.5)}
    got = engine.Engine._peer_median(_Stub(), table, None)
    assert got["peers"] == ["y/HARRIS", "z"] and got["rate"] == 0.7
