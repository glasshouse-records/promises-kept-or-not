"""An N-PX/A that restates a vote supersedes the earlier line (found 2026-11-19).

First Trust's 2026 N-PX/A for four trusts restated share counts, so the
original lines (different shares_voted) were not exact duplicates and 56,840
of them stayed is_duplicate = 0: summing shares counted those votes twice.
Morgan Stanley had 290 such lines in a 2025 filing. Supersession is per ballot
item (issuer, cusip, meeting, proposal, series), so an amendment that only
adds missing records leaves the original's other lines alone."""

from glasshouse import ledger


def _filing(c, acc, form, date, cik="1", period="06/30/2026"):
    c.execute("INSERT INTO filings (accession, cik, form_type, filing_date, period_of_report, "
              "source_url, retrieval_date) VALUES (?,?,?,?,?,'https://e','2026-11-19')",
              (acc, cik, form, date, period))


def _vote(c, acc, issuer, how, shares, series="S1"):
    c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, "
              "vote_series, how_voted, shares_voted) VALUES (?,?,'C','05/01/2026','Elect A',?,?,?)",
              (acc, issuer, series, how, shares))


def _live(c):
    return sorted(tuple(r) for r in c.execute("SELECT accession, issuer_name, how_voted, shares_voted FROM votes "
                                              "WHERE is_duplicate = 0"))


def test_restated_amendment_supersedes_the_original_item(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O", "N-PX", "2026-08-24")
    _filing(c, "A", "N-PX/A", "2026-08-25")
    _vote(c, "O", "X", "FOR", 100)        # restated in the amendment (split vote)
    _vote(c, "O", "X", "AGAINST", 50)
    _vote(c, "O", "Y", "FOR", 10)         # not in the amendment: stays
    _vote(c, "A", "X", "FOR", 120)
    _vote(c, "A", "X", "AGAINST", 30)
    _vote(c, "A", "Z", "FOR", 5)          # new record added by the amendment
    c.commit()
    ledger.dedupe_votes(c)
    assert _live(c) == [("A", "X", "AGAINST", 30), ("A", "X", "FOR", 120),
                        ("A", "Z", "FOR", 5), ("O", "Y", "FOR", 10)]
    assert ledger.duplicate_flags_stale(c) == ""


def test_latest_amendment_wins_and_other_filers_and_periods_are_untouched(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O", "N-PX", "2026-08-24")
    _filing(c, "A1", "N-PX/A", "2026-08-25")
    _filing(c, "A2", "N-PX/A", "2026-09-01")
    _filing(c, "P", "N-PX", "2025-08-20", period="06/30/2025")   # other period
    _filing(c, "Q", "N-PX", "2026-08-24", cik="2")               # other filer
    for acc, n in (("O", 1), ("A1", 2), ("A2", 3), ("P", 4), ("Q", 5)):
        _vote(c, acc, "X", "FOR", n)
    c.commit()
    ledger.dedupe_votes(c)
    assert _live(c) == [("A2", "X", "FOR", 3), ("P", "X", "FOR", 4), ("Q", "X", "FOR", 5)]


def test_scoped_run_applies_supersession_too(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O", "N-PX", "2026-08-24")
    _filing(c, "A", "N-PX/A", "2026-08-25")
    _vote(c, "O", "X", "FOR", 1)
    _vote(c, "A", "X", "FOR", 2)
    c.commit()
    ledger.dedupe_votes(c, ciks=["1"])
    assert _live(c) == [("A", "X", "FOR", 2)]


def test_two_originals_without_an_amendment_are_not_superseded(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O1", "N-PX", "2026-08-24")
    _filing(c, "O2", "N-PX", "2026-08-30")
    _vote(c, "O1", "X", "FOR", 1)
    _vote(c, "O2", "X", "FOR", 2)
    c.commit()
    ledger.dedupe_votes(c)
    assert len(_live(c)) == 2


# ── Mutation-testing gaps (scripts/mutate.sh dedupe) ────────────────────────

def test_latest_amendment_wins_whatever_order_its_lines_are_read(tmp_path):
    """The latest-amendment rank must be a MAX over every line of the item.
    Remembering only the last line seen let the earlier amendment survive
    whenever the later amendment's lines were read first (here both by row id
    and by accession, the two orders SQLite may return them in)."""
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O", "N-PX", "2026-08-24")
    _filing(c, "Z1", "N-PX/A", "2026-08-25")
    _filing(c, "A2", "N-PX/A", "2026-09-01")
    for acc, n in (("A2", 3), ("Z1", 2), ("O", 1)):   # latest first by row id and name
        _vote(c, acc, "X", "FOR", n)
    c.commit()
    assert ledger.dedupe_votes(c) == 2
    assert _live(c) == [("A2", "X", "FOR", 3)]


def test_an_amendment_filed_alone_or_first_is_never_superseded_by_itself(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "A", "N-PX/A", "2026-08-25")                       # no original on file
    _filing(c, "B", "N-PX/A", "2026-08-20", cik="2")              # amendment ranks first,
    _filing(c, "C", "N-PX", "2026-08-30", cik="2")                # original filed after it
    _vote(c, "A", "X", "FOR", 1)
    _vote(c, "B", "X", "FOR", 2)
    _vote(c, "C", "Y", "FOR", 3)
    c.commit()
    assert ledger.dedupe_votes(c) == 0
    assert len(_live(c)) == 3


def test_marked_count_sums_exact_duplicates_and_supersessions_across_filers(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    for cik in ("1", "2"):
        _filing(c, f"O{cik}", "N-PX", "2026-08-24", cik=cik)
        _filing(c, f"A{cik}", "N-PX/A", "2026-08-25", cik=cik)
        _vote(c, f"O{cik}", "X", "FOR", 1)    # superseded
        _vote(c, f"A{cik}", "X", "FOR", 2)
        _vote(c, f"A{cik}", "X", "FOR", 2)    # exact duplicate of the line above
    c.commit()
    assert ledger.dedupe_votes(c) == 4        # 2 exact + 2 superseded
    assert ledger.dedupe_votes(c) == 4        # re-runnable: same answer
    row = c.execute("SELECT marked FROM dedupe_runs ORDER BY id DESC").fetchone()
    assert row[0] == 4


def test_scoped_run_over_several_filers_and_no_further(tmp_path):
    """Scoping by two or more CIKs (one placeholder each), and supersession
    confined to the scope: a scoped run must not mark another filer's lines."""
    c = ledger.connect(tmp_path / "l.db")
    for cik in ("1", "2", "3"):
        _filing(c, f"O{cik}", "N-PX", "2026-08-24", cik=cik)
        _filing(c, f"A{cik}", "N-PX/A", "2026-08-25", cik=cik)
        _vote(c, f"O{cik}", "X", "FOR", 1)
        _vote(c, f"A{cik}", "X", "FOR", 2)
        _vote(c, f"A{cik}", "Y", "FOR", 5)
        _vote(c, f"A{cik}", "Y", "FOR", 5)
    c.commit()
    assert ledger.dedupe_votes(c, ciks=["3", "1"]) == 4
    flags = dict(c.execute("SELECT f.cik, SUM(v.is_duplicate) FROM votes v "
                           "JOIN filings f USING (accession) GROUP BY f.cik"))
    assert flags == {"1": 2, "2": 0, "3": 2}
    assert ledger.duplicate_flags_stale(c) != ""   # filer 2 never checked
    # Covering every filer that has new votes advances the watermark.
    assert ledger.dedupe_votes(c, ciks=["1", "2", "3"]) == 6
    assert ledger.duplicate_flags_stale(c) == ""


def test_an_empty_scope_does_nothing(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    _filing(c, "O", "N-PX", "2026-08-24")
    _vote(c, "O", "X", "FOR", 1)
    _vote(c, "O", "X", "FOR", 1)
    c.commit()
    assert ledger.dedupe_votes(c, ciks=[]) == 0
    assert c.execute("SELECT COUNT(*) FROM dedupe_runs").fetchone()[0] == 0
    assert len(_live(c)) == 2


def test_votes_a_filer_took_back_or_filed_under_a_second_trust_count_once(tmp_path):
    """Found in the review of 2026-12-29: 7,311 votes stood twice for American Century, 876 for Invesco."""
    c = ledger.connect(tmp_path / "l.db")
    whole, (acc, fund) = "0001353176-25-000010", ("0001021408-24-005858", "S000027862")
    assert (acc, fund) in ledger.UNUSABLE_FUNDS
    for a, cik in ((whole, "1"), (acc, "2"), ("OTHER", "3")):
        _filing(c, a, "N-PX", "2025-08-20", cik=cik)
    _vote(c, whole, "X", "FOR", 1)
    _vote(c, acc, "X", "FOR", 2, series=fund)
    _vote(c, acc, "X", "FOR", 3)              # the filing's other funds stay
    _vote(c, "OTHER", "X", "FOR", 4, series=fund)
    c.commit()
    ledger.dedupe_votes(c)
    assert _live(c) == [(acc, "X", "FOR", 3), ("OTHER", "X", "FOR", 4)]
    before = ledger.dedupe_rules()
    ledger.UNUSABLE_FUNDS["z", "z"] = "a new one"
    try:
        assert ledger.dedupe_rules() != before
    finally:
        del ledger.UNUSABLE_FUNDS["z", "z"]
