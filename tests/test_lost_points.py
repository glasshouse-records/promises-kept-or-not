"""Twelve N-PX filings of 2024 lost the decimal point in some lines: 3458.000000 became 3458000000, in
whole batches of about 500 lines. Found by the reviewer of 2026-12-30."""

import pytest
import test_attack_votes as votes

w = votes.w                     # fixture
MILLION = 10**6


def _batch(w, acc="N", lines=250, shares=5000 * MILLION):
    """The rest of a damaged batch: other companies, every count a million times too large."""
    for i in range(lines):
        w.vote(acc, "FOR", "Report on pay", cusip=f"{i:05d}Z100", name=f"Company {i}", shares=shares)


def _cummins(w, lines=250):
    """Cummins, 2024-05-14: 359 shares against eight directors, 2 shares for them, printed as 2000000."""
    w.filing("N")
    w.vote("N", "AGAINST", "Report on climate", fund="S1", shares=359)
    _batch(w, lines=lines)
    w.vote("N", "FOR", "Report on climate", fund="S2", shares=2 * MILLION)
    w.vote("N", "FOR", "Report on lobbying", fund="S2", shares=2)
    w.vote("N", "FOR", "Report on lobbying", fund="S1", shares=359)
    return w.engine()


def _of(e, name="Exxon"):
    return {r[0]: r[1] for r in e.db.execute(
        "SELECT description, position FROM proposals WHERE issuer_name=?", (name,))}


def test_a_count_a_million_times_too_large_turns_no_vote_round(w):
    e = _cummins(w)
    assert _of(e) == {"Report on climate": "AGAINST", "Report on lobbying": "FOR"}
    assert e.db.execute("SELECT value FROM meta WHERE key='lost_point_lines'").fetchone()[0] == "251"


def test_the_lines_behind_the_decision_show_the_true_count(w):
    e = _cummins(w)
    pid = e.db.execute("SELECT proposal_id FROM proposals WHERE description='Report on climate' "
                       "AND issuer_name='Exxon'").fetchone()[0]
    assert e.fund_votes(pid)["result"]["shares"] == {"for": 2, "against": 359, "other": 0}
    assert sorted(r[0] for r in e.db.execute("SELECT shares FROM proposal_lines WHERE proposal_id=?", (pid,))) == [2, 359]


def test_the_true_counts_of_the_same_meeting_do_not_vanish(w):
    """GMO at Lennar, 2024-04-10: three shareholder proposals looked like a few stray shares."""
    w.filing("N")
    _batch(w)
    for text in ("Report on pay", "Report on tax", "Report on water"):
        w.vote("N", "FOR", text, shares=3458 * MILLION)
    for text in ("Report on climate", "Report on lobbying"):
        w.vote("N", "FOR", text, shares=3458)
    assert len(_of(w.engine())) == 5


def test_a_batch_may_hold_split_votes_and_lines_without_a_count(w):
    """Capital Group at Broadcom: 45945.9549 and 59050.0451 shares lost their points too."""
    w.filing("N")
    _batch(w, lines=120)
    w.vote("N", "AGAINST", "Report on climate", shares=45945954900)
    w.vote("N", "FOR", "Report on climate", shares=59050045100)
    w.vote("N", "FOR", "Report on tax", shares=0)
    _batch(w, lines=120)
    w.vote("N", "FOR", "Report on climate", fund="S2", shares=900_000)
    assert _of(w.engine())["Report on climate"] == "FOR"
    # the same lines alone are 56 to 44: without the repair the 900,000 true shares weigh nothing


@pytest.mark.parametrize("lines, shares", [(100, 5000 * MILLION), (250, 5 * MILLION)])
def test_round_numbers_a_manager_really_held_stay(w, lines, shares):
    """Franklin's income funds hold whole millions of shares; no more than 82 such lines stand in a row
    there, and none has a billion."""
    w.filing("N")
    w.vote("N", "AGAINST", "Report on climate", fund="S1", shares=359)
    _batch(w, lines=lines, shares=shares)
    w.vote("N", "FOR", "Report on climate", fund="S2", shares=2 * MILLION)
    e = w.engine()
    assert _of(e) == {"Report on climate": "FOR"}
    assert e.db.execute("SELECT value FROM meta WHERE key='lost_point_lines'").fetchone()[0] == "0"


@pytest.mark.parametrize("category, table", [("DIRECTOR ELECTIONS", "director_votes"),
                                             ("SECTION 14A SAY-ON-PAY VOTES", "pay_votes")])
def test_votes_on_directors_and_pay_are_repaired_too(w, category, table):
    """157 of the 175 decisions this error turned round were on directors (150) and pay (7)."""
    w.filing("N")
    w.vote("N", "AGAINST", "Jane Doe", fund="S1", shares=359)
    _batch(w)
    w.vote("N", "FOR", "Jane Doe", fund="S2", shares=2 * MILLION)
    w.c.execute("UPDATE votes SET vote_source='ISSUER', category_type=? WHERE issuer_name='Exxon'", (category,))
    assert [r[0] for r in w.engine().db.execute(f"SELECT position FROM {table}")] == ["AGAINST"]


def test_with_or_against_management_is_weighed_with_the_true_count(w):
    w.filing("N")
    w.vote("N", "AGAINST", "Report on climate", fund="S1", shares=359)
    _batch(w)
    w.vote("N", "FOR", "Report on climate", fund="S2", shares=2 * MILLION)
    w.c.execute("UPDATE votes SET management_recommendation=CASE how_voted WHEN 'FOR' THEN 'AGAINST' ELSE 'FOR' END "
                "WHERE issuer_name='Exxon'")
    assert w.engine().db.execute("SELECT mgmt_rec FROM proposals WHERE issuer_name='Exxon'").fetchone()[0] == "WITH"


def test_a_line_without_a_count_does_not_end_a_batch(w):
    w.filing("N")
    w.vote("N", "AGAINST", "Report on climate", fund="S1", shares=359)
    _batch(w, lines=120)
    w.vote("N", "FOR", "Report on tax", shares=None)
    _batch(w, lines=120)
    w.vote("N", "FOR", "Report on climate", fund="S2", shares=2 * MILLION)
    assert _of(w.engine())["Report on climate"] == "AGAINST"


def test_a_line_of_another_filing_keeps_its_count(w):
    """Its number lies inside the batch, but two million shares there are two million."""
    w.filing("N")
    w.filing("O", inst="other", cik="2")
    _batch(w, lines=125)
    w.vote("O", "FOR", "Report on climate", fund="S8", shares=2 * MILLION)
    _batch(w, lines=125)
    w.vote("O", "AGAINST", "Report on climate", fund="S9", shares=359)
    assert _of(w.engine())["Report on climate"] == "FOR"
