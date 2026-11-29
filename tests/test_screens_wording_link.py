"""Screens match ballots across managers with the same wording links as engine.peers."""
from __future__ import annotations

from test_screens import _build, _ledger, _s3

from glasshouse import screens

SHORT = "Report on Climate Transition Plan {i}"
LONG = "Climate Transition Plan {i} Requesting Comprehensive Annual Disclosure Regarding Alignment"


def _eng(tmp_path, name, two_items=False):
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4")):
        inst(iid, [cik])
    for i in range(40):
        vote("1", i, "AGAINST", desc=SHORT.format(i=i))        # alpha: ISS short title
        for cik in ("2", "3", "4"):
            vote(cik, i, "FOR", desc=LONG.format(i=i))          # others: issuer long title
        if two_items:                                           # gamma filed both: two items
            vote("3", i, "FOR", desc=SHORT.format(i=i))
    return _build(c, path, tmp_path)


def test_s3_counts_two_wordings_of_one_proposal_as_one_shared_ballot(tmp_path):
    eng = _eng(tmp_path, "link")
    hits = _s3(eng)
    assert [(h["entity"], h["n_ballots"], h["entity_rate"], h["peer_median"])
            for h in hits] == [("alpha", 40, 0.0, 1.0)]
    # stable candidate keys: the entity's own ballot keys, not a union-find root
    assert len(hits[0]["example_ballot_keys"]) == 3
    row = eng.peers(theme="climate", year=2024)["result"]["managers"]["alpha"]
    assert row["shared_proposals"] == hits[0]["n_ballots"]


def test_s3_keeps_two_distinct_proposals_at_one_meeting_separate(tmp_path):
    eng = _eng(tmp_path, "sep", two_items=True)
    assert all(h["entity"] != "alpha" for h in _s3(eng))


def test_theme_ballots_link_wordings_for_s1_s2_s4(tmp_path):
    eng = _eng(tmp_path, "tb")
    stats = {"collapsed": 0, "mixed": 0, "catch": set(), "amb": set()}
    by_bk = screens._theme_ballots(eng, "climate", False, stats)
    assert len(by_bk) == 40 and all(len(v) == 4 for v in by_bk.values())
    sep = screens._theme_ballots(_eng(tmp_path, "tb2", two_items=True), "climate", False,
                                 dict(stats, catch=set(), amb=set()))
    assert len(sep) == 80


def test_peer_median_rule_describes_adviser_key_dedupe(tmp_path):
    rule = _eng(tmp_path, "rule").peers(theme="climate", year=2024)["result"]["peer_median"]["rule"]
    assert "each voting adviser key once" in rule and "one firm once" not in rule
