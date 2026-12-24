"""The vote table says what the filer last said, once, in full (audit 2026-12-23)."""

import itertools

import pytest

from glasshouse import engine, ledger
from glasshouse.ingest import npx, thirteenf


def _ledger(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m', 'Manager')")
    return c


def _filing(c, acc, form="N-PX", day="2024-08-28", cik="1", period="06/30/2024"):
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, filing_date, "
              "period_of_report, source_url, retrieval_date) "
              "VALUES (?,?,'m',?,?,?,'https://e','2026-01-01')", (acc, cik, form, day, period))


def _vote(c, acc, how, shares, item="Elect A", cusip="C1", issuer="X", series="S1"):
    c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, "
              "vote_series, how_voted, shares_voted, vote_source) "
              "VALUES (?,?,?,'05/01/2024',?,?,?,?,'SECURITY HOLDER')",
              (acc, issuer, cusip, item, series, how, shares))


def _live(c):
    return sorted(tuple(r) for r in c.execute(
        "SELECT accession, cusip, how_voted, shares_voted FROM votes WHERE is_duplicate = 0"))


@pytest.mark.parametrize("order", list(itertools.permutations(["O", "A"])))
def test_an_amendment_wins_whichever_filing_was_read_first(tmp_path, order):
    c = _ledger(tmp_path)
    _filing(c, "O")
    _filing(c, "A", "N-PX/A", "2024-09-10")
    lines = {"O": [("FOR", 100)], "A": [("FOR", 100), ("AGAINST", 20)]}
    for acc in order:
        for how, n in lines[acc]:
            _vote(c, acc, how, n)
    ledger.dedupe_votes(c)
    assert _live(c) == [("A", "C1", "AGAINST", 20), ("A", "C1", "FOR", 100)]


@pytest.mark.parametrize("order", list(itertools.permutations(["O", "A"])))
def test_a_restated_filing_replaces_a_line_whose_cusip_it_corrected(tmp_path, order):
    """Invesco 2024: one Exxon vote shipped twice, under the wrong and the corrected CUSIP."""
    c = _ledger(tmp_path)
    _filing(c, "O")
    _filing(c, "A", "N-PX/A", "2024-09-10")
    for acc in order:
        _vote(c, acc, "FOR", 5, cusip="OTHER", issuer="Y")
        _vote(c, acc, "FOR", 7, cusip="THIRD", issuer="Z")
        _vote(c, acc, "FOR", 8, cusip="FOURTH", issuer="V")
        _vote(c, acc, "FOR", 519, cusip="WRONG" if acc == "O" else "RIGHT")
    _vote(c, "O", "FOR", 1, cusip="ONLYOLD", issuer="W")     # not restated: stays, disclosed
    ledger.dedupe_votes(c)
    assert [r[:2] for r in _live(c)] == [("A", "FOURTH"), ("A", "OTHER"), ("A", "RIGHT"),
                                         ("A", "THIRD"), ("O", "ONLYOLD")]


def test_an_amendment_that_only_adds_items_leaves_the_rest_of_the_meeting(tmp_path):
    c = _ledger(tmp_path)
    _filing(c, "O")
    _filing(c, "A", "N-PX/A", "2024-09-10")
    for i in range(4):
        _vote(c, "O", "FOR", 10, item=f"Item {i}")
    _vote(c, "A", "AGAINST", 10, item="Item forgotten")
    ledger.dedupe_votes(c)
    assert len(_live(c)) == 5


def test_flags_that_are_already_right_are_not_rewritten(tmp_path):
    """The flags used to be cleared and set again on 25 million rows each time."""
    c = _ledger(tmp_path)
    _filing(c, "O")
    for _ in range(3):
        _vote(c, "O", "FOR", 10)
    assert ledger.dedupe_votes(c) == 2
    c.execute("CREATE TABLE touched (id)")
    c.execute("CREATE TRIGGER t AFTER UPDATE ON votes BEGIN INSERT INTO touched VALUES (new.id); END")
    assert ledger.dedupe_votes(c) == 2
    assert c.execute("SELECT COUNT(*) FROM touched").fetchone()[0] == 0


# ---- a position counts every share, also the abstaining ones

@pytest.mark.parametrize("shares, position", [
    ((127, 0, 289_272), "ABSTAIN"),      # State Street, Jack in the Box: was reported FOR
    ((96, 0, 4), "FOR"), ((0, 96, 4), "AGAINST"), ((50, 0, 50), "SPLIT"),
    ((40, 40, 20), "SPLIT"), ((95, 0, 5), "SPLIT"), ((0, 0, 9), "ABSTAIN"), ((0, 0, 0), "NONE"),
])
def test_position_of_a_manager(tmp_path, shares, position):
    c = _ledger(tmp_path)
    _filing(c, "O")
    for i, (how, n) in enumerate(zip(("FOR", "AGAINST", "ABSTAIN"), shares, strict=True)):
        if n:
            _vote(c, "O", how, n, series=f"S{i}", item="Report on climate risk")
    if not any(shares):
        _vote(c, "O", "DID NOT VOTE", 9, item="Report on climate risk")
    ledger.dedupe_votes(c)
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {})
    e = engine.Engine(tmp_path / "e.db", tmp_path / "l.db")
    assert e.db.execute("SELECT position FROM proposals").fetchone()[0] == position


# ---- a damaged file is refused, never read in part

TABLE = ("<proxyTable><issuerName>N{0}</issuerName><meetingDate>05/01/2024</meetingDate>"
         "<voteDescription>d</voteDescription><vote><voteRecord><howVoted>FOR</howVoted>"
         "<sharesVoted>1</sharesVoted></voteRecord></vote></proxyTable>")


def test_a_damaged_vote_file_is_an_error(tmp_path):
    whole = "<t>" + "".join(TABLE.format(i) for i in range(10)) + "</t>"
    p = tmp_path / "v.xml"
    p.write_text(whole)
    assert len(list(npx.iter_vote_rows(p))) == 10
    for broken in (whole[:len(whole) // 2], whole.replace("N4", "N<4"),
                   whole.replace("<sharesVoted>1</sharesVoted></voteRecord>", "<sharesVoted>1", 1)):
        p.write_text(broken)
        with pytest.raises(ValueError, match="damaged"):
            list(npx.iter_vote_rows(p))


def test_a_damaged_holdings_file_is_an_error(tmp_path):
    p = tmp_path / "h.xml"
    row = "<infoTable><nameOfIssuer>A</nameOfIssuer><value>1</value></infoTable>"
    p.write_text(f"<t>{row * 3}</t>")
    assert len(list(thirteenf.iter_holdings(p))) == 3
    p.write_text(f"<t>{row * 3}"[:-20])
    with pytest.raises(ValueError, match="damaged"):
        list(thirteenf.iter_holdings(p))


# ---- 13-F values filed in thousands

def _holdings(c, acc, cik, scale):
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, filing_date, "
              "period_of_report, source_url, retrieval_date) VALUES (?,?,'m','13F-HR',"
              "'2026-05-01','2026-03-31','https://e','2026-05-02')", (acc, cik))
    c.executemany("INSERT INTO holdings (accession, issuer_name, cusip, value_usd, shares, "
                  "shares_type) VALUES (?,'X',?,?,1000,'SH')",
                  [(acc, f"C{i}", int((i + 1) * 100_000 * scale)) for i in range(30)])


def test_a_filing_in_thousands_is_noticed_corrected_once_and_noted(tmp_path):
    c = _ledger(tmp_path)
    _holdings(c, "GOOD1", "1", 1)
    _holdings(c, "GOOD2", "2", 1.02)
    _holdings(c, "GOOD3", "4", 0.99)
    _holdings(c, "SMALL", "3", 0.001)
    assert any("SMALL" in b for b in ledger.promotion_blockers(c))
    assert ledger.correct_13f_units(c) == ["SMALL"]
    assert ledger.correct_13f_units(c) == []
    assert c.execute("SELECT value_usd FROM holdings WHERE accession='SMALL' AND cusip='C0'"
                     ).fetchone()[0] == 100_000
    assert "thousand" in c.execute("SELECT notes FROM filings WHERE accession='SMALL'").fetchone()[0]
    assert not any("13-F" in b for b in ledger.promotion_blockers(c))


# ---- a corrected report period survives a re-read

def test_rereading_a_legacy_filing_keeps_its_corrected_period(tmp_path, monkeypatch):
    from glasshouse.ingest.edgar import Filing
    f = Filing(cik="1", company_name="M", accession_number="0001-23-1", form_type="N-PX", filing_date="2023-08-28",
               period_of_report="2022-06-30", primary_document="d.htm")
    text = ("Reporting Period: 07/01/2022 - 06/30/2023 " + "Meeting Date: May 01, 2023 x " * 10)
    monkeypatch.setattr(npx.legacy_pe, "load_filing_texts", lambda _f: ({"d.htm": text}, ""))
    monkeypatch.setattr(npx.legacy_iss, "detect_format", lambda _d: "proxyedge")
    seen = []
    monkeypatch.setattr(npx.legacy_pe, "ingest_filing_from_sources",
                        lambda _c, filing, _i, _t: seen.append(filing) or 1)
    c = _ledger(tmp_path)
    npx._reingest_legacy(c, f, "m", "2026-01-01", "proxyedge",
                         {"votes": 0, "filings": 0, "failed": 0, "skipped": 0})
    assert seen[0].period_of_report == "2023-06-30" and seen[0].period_note
