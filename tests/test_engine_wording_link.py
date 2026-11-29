"""Wording variants of ONE shareholder proposal (ISS short title vs the issuer's long
title) link only when the match is one-to-one within issuer + meeting + theme."""
from glasshouse.engine import link_wordings


def row(pid, ent, key, *, cusip="037833100", issuer="Apple Inc.", date="2024-03-01",
        themes=",lobbying-disclosure,", opp=0, desc="Report on lobbying"):
    return {"proposal_id": pid, "ent": ent, "ballot_key": key, "cusip": cusip,
            "issuer_name": issuer, "meeting_date": date, "themes": themes,
            "oppositional": opp, "description": desc}


def ballots(*rows):
    return [{"row": r, "rows": [r]} for r in rows]


SHORT, LONG = "k|short", "k|long"


def test_short_and_long_title_link_when_one_each():
    b = ballots(row(1, "blackrock/BIS", SHORT), row(2, "vanguard", LONG))
    assert link_wordings(b) == [tuple(sorted((SHORT, LONG)))]


def test_two_proposals_in_one_meeting_never_link():
    b = ballots(row(1, "a", "k|1"), row(2, "b", "k|2"), row(3, "c", "k|3"))
    assert link_wordings(b) == []


def test_a_manager_who_filed_both_proves_two_items():
    b = ballots(row(1, "a", SHORT), row(2, "a", LONG))
    assert link_wordings(b) == []


def test_different_meeting_issuer_theme_never_link():
    base = row(1, "a", SHORT)
    for other in (row(2, "b", LONG, date="2024-03-02"),
                  row(2, "b", LONG, cusip="594918104", issuer="Microsoft"),
                  row(2, "b", LONG, cusip="037833200", issuer="Apple Computer Co"),
                  row(2, "b", LONG, themes=",climate,"),
                  row(2, "b", LONG, opp=1)):
        assert link_wordings(ballots(base, other)) == []


def test_lobbying_and_political_contributions_never_link():
    b = ballots(row(1, "a", SHORT, desc="Report on Lobbying Payments"),
                row(2, "b", LONG, desc="Report on Political Contributions"))
    assert link_wordings(b) == []
