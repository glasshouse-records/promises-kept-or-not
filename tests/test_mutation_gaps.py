"""Tests written to kill mutants that `scripts/mutate.sh` found surviving.

Each test names the module it hardens. Pure-function gaps live as properties
in tests/test_properties.py; this file holds the ones that need a ledger.
"""

from __future__ import annotations

from glasshouse import ledger, scoring


def _enf(c, company, rtype, date, dup=0, ref=""):
    c.execute("INSERT INTO enforcement_actions (agency, company_name, action_date, "
              "resolution_type, primary_ref, source_url, retrieval_date, is_duplicate) "
              "VALUES ('SEC', ?, ?, ?, ?, 'u', '2026-01-01', ?)",
              (company, date, rtype, ref or f"{company}-{rtype}-{date}", dup))


def test_company_scores_counts_each_action_once_and_never_quarantined(tmp_path, monkeypatch):
    """scoring.company_scores had no test at all (every mutant: 'no tests').
    It is the cross-company ranking: a duplicate row would double a score,
    an allegation would score a company on an unproven claim."""
    import datetime as dt

    class _Today(dt.date):
        @classmethod
        def today(cls):
            return cls(2030, 1, 1)
    monkeypatch.setattr(scoring, "date", _Today)
    c = ledger.connect(tmp_path / "l.db")
    _enf(c, "Alpha", "guilty_plea", "2030-01-01")
    _enf(c, "Alpha", "guilty_plea", "2030-01-01", dup=1, ref="dup")  # same action, live copy
    _enf(c, "Beta", "dpa", "2030-01-01")
    _enf(c, "Beta", "allegation", "2030-01-01")
    _enf(c, "Gamma", "unverified", "2030-01-01")
    _enf(c, "Delta", "expulsion", "2030-01-01")
    c.commit()
    got = scoring.company_scores(c)
    assert [(s["company"], s["raw"], s["n_scored_actions"]) for s in got] == [
        ("Alpha", 10.0, 1), ("Beta", 7.0, 1), ("Delta", 2.0, 1)]
    assert [s["company"] for s in scoring.company_scores(c, limit=2)] == ["Alpha", "Beta"]


# ── ingest/nport.py ──────────────────────────────────────────────────────────

NPORT_TWO = """<?xml version="1.0"?>
<edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><formData><invstOrSecs>
  <invstOrSec>
    <name>ACME CORP</name><lei>LEI0000000000000ACME</lei><title>Acme common</title>
    <cusip>00099x105</cusip><identifiers><isin>us00099x1050</isin></identifiers>
    <balance>1,234.5</balance><valUSD>98,765.99</valUSD><pctVal>0.37</pctVal>
  </invstOrSec>
  <invstOrSec>
    <name>BETA PLC</name><cusip>N/A</cusip><identifiers><isin/></identifiers>
    <balance>n/a</balance><valUSD></valUSD>
  </invstOrSec>
</invstOrSecs></formData></edgarSubmission>"""


def test_nport_every_position_and_field_is_kept(tmp_path):
    """Only one position and four fields were asserted before: dropping the
    second position, the title, the percentage, or the comma-number parsing
    all survived mutation."""
    from glasshouse.ingest.nport import iter_positions
    p = tmp_path / "primary_doc.xml"
    p.write_text(NPORT_TWO)
    assert list(iter_positions(p)) == [
        {"issuer_name": "ACME CORP", "lei": "LEI0000000000000ACME", "title_class": "Acme common",
         "cusip": "00099X105", "isin": "US00099X1050", "shares": 1234.5,
         "value_usd": 98765, "pct_val": 0.37},
        # unparseable / missing numbers are 0, missing text is "" — never invented
        {"issuer_name": "BETA PLC", "lei": "", "title_class": "", "cusip": "N/A", "isin": "",
         "shares": 0.0, "value_usd": 0, "pct_val": 0.0},
    ]


class _FakeFiling:
    cik = "0000012345"
    form_type = "NPORT-P"
    filing_date = "2025-02-27"
    period_of_report = "2024-12-31"

    def __init__(self, acc):
        self.accession_number = acc
        self.accession_clean = acc.replace("-", "")
        self.directory_url = f"https://www.sec.gov/Archives/edgar/data/12345/{self.accession_clean}"


def test_ingest_nport_records_provenance_rows_and_is_idempotent(tmp_path, monkeypatch):
    from glasshouse.ingest import nport
    # the failing filing comes first: a failure must not end the run
    filings = [_FakeFiling("0000012345-25-000002"), _FakeFiling("0000012345-25-000001")]
    asked = []

    def list_filings(cik, forms, limit=None):
        asked.append((cik, limit))
        return filings if forms == ["NPORT-P"] and cik == "12345" else []
    monkeypatch.setattr(nport, "list_filings", list_filings)
    monkeypatch.setattr(nport.http, "CACHE_DIR", tmp_path / "cache")
    fetched = []

    def download(url, dest):
        fetched.append(url)
        if "000002" in url:
            raise OSError("connection reset")  # must not leave an orphan filing row
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(NPORT_TWO)
        return dest
    monkeypatch.setattr(nport.http, "download", download)
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('acme', 'Acme')")
    stats = nport.ingest_nport(c, "12345", institution_id="acme", max_filings=None)
    assert stats == {"filings": 1, "skipped": 1, "positions": 2}
    assert fetched[1] == filings[1].directory_url + "/primary_doc.xml"
    f = c.execute("SELECT * FROM filings").fetchall()
    assert len(f) == 1
    f = f[0]
    assert (f["accession"], f["cik"], f["institution_id"], f["form_type"], f["filing_date"],
            f["period_of_report"], f["source_url"]) == (
        "0000012345-25-000001", "0000012345", "acme", "NPORT-P", "2025-02-27", "2024-12-31",
        filings[1].directory_url)
    assert f["retrieval_date"]
    h = [tuple(r) for r in c.execute(
        "SELECT accession, issuer_name, cusip, title_class, value_usd, shares, shares_type, "
        "put_call, discretion, voting_sole, voting_shared, voting_none FROM holdings ORDER BY id")]
    assert h == [
        ("0000012345-25-000001", "ACME CORP", "00099X105", "Acme common", 98765, 1234.5, "SH",
         "", "", 0, 0, 0),
        ("0000012345-25-000001", "BETA PLC", "N/A", "", 0, 0.0, "SH", "", "", 0, 0, 0)]
    # Second run: the stored filing is skipped, the failed one is retried.
    fetched.clear()
    stats = nport.ingest_nport(c, "12345")              # default: newest filing only
    assert asked[-1] == ("12345", 1)
    assert stats == {"filings": 0, "skipped": 2, "positions": 0}
    assert fetched == [filings[0].directory_url + "/primary_doc.xml"]
    assert c.execute("SELECT COUNT(*) FROM holdings").fetchone()[0] == 2


# ── ingest/thirteenf.py ──────────────────────────────────────────────────────

INFOTABLE = """<?xml version="1.0"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable>
    <nameOfIssuer>ACME CORP</nameOfIssuer><titleOfClass>COM</titleOfClass>
    <cusip>00099x105</cusip><value>1,234,567</value>
    <shrsOrPrnAmt><sshPrnamt>10,000</sshPrnamt><sshPrnamtType>PRN</sshPrnamtType></shrsOrPrnAmt>
    <putCall>Put</putCall><investmentDiscretion>SOLE</investmentDiscretion>
    <votingAuthority><Sole>7,000</Sole><Shared>2000</Shared><None>1000</None></votingAuthority>
  </infoTable>
  <infoTable>
    <nameOfIssuer>BETA PLC</nameOfIssuer><cusip>G0000X101</cusip><value>n/a</value>
    <shrsOrPrnAmt><sshPrnamt></sshPrnamt></shrsOrPrnAmt>
  </infoTable>
</informationTable>"""

_HOLDING_COLS = ("accession, issuer_name, cusip, title_class, value_usd, shares, shares_type, "
                 "put_call, discretion, voting_sole, voting_shared, voting_none")


def test_13f_every_holding_and_field_is_kept(tmp_path):
    """Before this, only test_phase4567 touched the 13-F parser, through a
    site page: put/call, voting authority, share type and the 'SH' default
    were never asserted."""
    from glasshouse.ingest.thirteenf import iter_holdings
    p = tmp_path / "infotable.xml"
    p.write_text(INFOTABLE)
    assert list(iter_holdings(p)) == [
        {"issuer_name": "ACME CORP", "cusip": "00099X105", "title_class": "COM",
         "value_usd": 1234567, "shares": 10000.0, "shares_type": "PRN", "put_call": "Put",
         "discretion": "SOLE", "voting_sole": 7000, "voting_shared": 2000, "voting_none": 1000},
        # unparseable / missing numbers are 0, missing text "", share type defaults to SH
        {"issuer_name": "BETA PLC", "cusip": "G0000X101", "title_class": "", "value_usd": 0,
         "shares": 0.0, "shares_type": "SH", "put_call": "", "discretion": "",
         "voting_sole": 0, "voting_shared": 0, "voting_none": 0},
    ]


def test_13f_info_table_is_the_xml_that_is_not_the_cover_or_a_rendering(monkeypatch):
    from glasshouse.ingest import thirteenf
    f = _FakeFiling("0000012345-25-000009")
    listing = [{"name": "primary_doc.xml"}, {}, {"name": "xslForm13F_X02/infotable.xml"},
               {"name": "0000012345-25-000009.txt"}, {"name": "Form13F_InfoTable.XML"},
               {"name": "second.xml"}]
    monkeypatch.setattr(thirteenf, "filing_directory",
                        lambda filing: listing if filing is f else [])
    assert thirteenf.find_infotable_url(f) == f"{f.directory_url}/Form13F_InfoTable.XML"
    monkeypatch.setattr(thirteenf, "filing_directory",
                        lambda filing: [{"name": "primary_doc.xml"}])
    assert thirteenf.find_infotable_url(f) is None


def test_ingest_13f_records_provenance_rows_and_is_idempotent(tmp_path, monkeypatch):
    from glasshouse.ingest import thirteenf
    a, b, d = (_FakeFiling(f"0000012345-25-00000{i}") for i in (1, 2, 4))
    for x in (a, b, d):
        x.form_type = "13F-HR"
    listed = [b, a]                                  # b first: it has no info table
    asked = []

    def list_filings(cik, forms, limit=None):
        asked.append(limit)
        return list(listed) if forms == ["13F-HR", "13F-HR/A"] and cik == "12345" else []
    monkeypatch.setattr(thirteenf, "list_filings", list_filings)
    # b has no info table: skipped without a filing row, and the run goes on
    monkeypatch.setattr(thirteenf, "find_infotable_url",
                        lambda f: None if f is b else f"{f.directory_url}/infotable.xml")
    monkeypatch.setattr(thirteenf.http, "CACHE_DIR", tmp_path / "cache")
    fetched = []

    def download(url, dest):
        fetched.append((url, dest.name))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(INFOTABLE)
        return dest
    monkeypatch.setattr(thirteenf.http, "download", download)
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('acme', 'Acme')")
    stats = thirteenf.ingest_13f(c, "12345", institution_id="acme", max_filings=None)
    assert stats == {"filings": 1, "skipped": 0, "holdings": 2}
    assert fetched == [(a.directory_url + "/infotable.xml", "infotable.xml")]
    f = [tuple(r) for r in c.execute(
        "SELECT accession, cik, institution_id, form_type, filing_date, period_of_report, "
        "source_url FROM filings")]
    assert f == [(a.accession_number, "0000012345", "acme", "13F-HR", "2025-02-27",
                  "2024-12-31", a.directory_url)]
    h = [tuple(r) for r in c.execute(f"SELECT {_HOLDING_COLS} FROM holdings ORDER BY id")]
    assert h == [
        (a.accession_number, "ACME CORP", "00099X105", "COM", 1234567, 10000.0, "PRN", "Put",
         "SOLE", 7000, 2000, 1000),
        (a.accession_number, "BETA PLC", "G0000X101", "", 0, 0.0, "SH", "", "", 0, 0, 0)]
    # Second run: the stored filing is skipped, not re-fetched, and a new one after it
    # is still ingested.
    fetched.clear()
    listed[:] = [a, d]
    assert thirteenf.ingest_13f(c, "12345") == {"filings": 1, "skipped": 1, "holdings": 2}
    assert asked[-1] == 1                            # default: newest filing only
    assert fetched == [(d.directory_url + "/infotable.xml", "infotable.xml")]
    assert c.execute("SELECT COUNT(*) FROM holdings").fetchone()[0] == 4


def test_13f_info_table_with_xml_comments_still_parses(tmp_path):
    """Found 2026-12-04 while triaging mutants: the 13-F parser called
    etree.QName() on every child, which raises on a comment node, so one
    comment inside an <infoTable> aborted the filer's whole 13-F ingest. The
    N-PX and N-PORT parsers already skip non-element nodes."""
    from glasshouse.ingest.thirteenf import iter_holdings
    p = tmp_path / "infotable.xml"
    p.write_text(INFOTABLE.replace("<nameOfIssuer>ACME CORP",
                                   "<!-- generated --><nameOfIssuer>ACME CORP")
                          .replace("<value>1,234,567</value>",
                                   "<value>1,234,567</value><?pi x?>"))
    rows = list(iter_holdings(p))
    assert [(r["issuer_name"], r["value_usd"], r["voting_sole"]) for r in rows] == [
        ("ACME CORP", 1234567, 7000), ("BETA PLC", 0, 0)]


def test_a_failed_13f_download_skips_that_filing_and_the_run_goes_on(tmp_path, monkeypatch):
    """One failed download used to raise out of ingest_13f, so every later
    filing in the run was never tried. Like N-PORT: nothing is recorded for
    the failed filing, the rest are ingested, and the next run retries it."""
    from glasshouse.ingest import thirteenf
    bad, good = _FakeFiling("0000012345-25-000001"), _FakeFiling("0000012345-25-000002")
    unlisted = _FakeFiling("0000012345-25-000003")
    monkeypatch.setattr(thirteenf, "list_filings",
                        lambda cik, forms, limit=None: [unlisted, bad, good])

    def find(f):                      # the directory listing is a network call too
        if f is unlisted and state["down"]:
            raise OSError("503 on index.json")
        return f"{f.directory_url}/it.xml"
    monkeypatch.setattr(thirteenf, "find_infotable_url", find)
    monkeypatch.setattr(thirteenf.http, "CACHE_DIR", tmp_path / "cache")
    state = {"down": True}

    def download(url, dest):
        if state["down"] and url.startswith(bad.directory_url):
            raise OSError("503")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(INFOTABLE)
        return dest
    monkeypatch.setattr(thirteenf.http, "download", download)
    c = ledger.connect(tmp_path / "l.db")
    assert thirteenf.ingest_13f(c, "12345", max_filings=None) == {
        "filings": 1, "skipped": 2, "holdings": 2}
    c.rollback()                      # whatever the caller does, no row for `bad` survives
    accs = [r[0] for r in c.execute("SELECT accession FROM filings")]
    assert accs == [good.accession_number]
    state["down"] = False
    assert thirteenf.ingest_13f(c, "12345", max_filings=None) == {
        "filings": 2, "skipped": 1, "holdings": 4}
    assert c.execute("SELECT COUNT(*) FROM holdings WHERE accession = ?",
                     (bad.accession_number,)).fetchone()[0] == 2
