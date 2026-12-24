"""Which penalty rows may be published.

Found 2026-12-23: the dataset had shipped 236 hand-typed penalties (some false), about 300
private individuals named in case titles, and 30 lawsuits filed under a manager that the
court text merely mentioned. So publication is by a closed list of official sources whose
rows name the penalised organisation and link the case, never by excluding bad ones.
"""

import csv
import gzip
import sqlite3

import pytest

from glasshouse import engine, ledger, publish, release
from glasshouse.ledger import EnforcementAction


def _row(agency, name, resolution="administrative_action", kind="live",
         url="https://www.federalreserve.gov/x.htm", ref="r"):
    return EnforcementAction(agency=agency, company_name=name, resolution_type=resolution,
                             source_kind=kind, source_url=url, primary_ref=ref + name,
                             action_date="2020-01-01")


GOOD = [_row("Federal Reserve", "Example Bancorp, Dayton, Ohio"),
        _row("EPA (ECHO)", "EXAMPLE OIL CO", "civil_violation",
             url="https://echo.epa.gov/enforcement-case-report?id=1")]
BAD = {
    "hand-typed": _row("DOJ/SEC (FCPA)", "Typed Corp", "dpa", "curated_snapshot"),
    "hand-typed under a good agency": _row("Federal Reserve", "Typed Bank", kind="curated_snapshot"),
    "person from a case title": _row("DOJ (FCPA)", "Jane Roe", "unverified"),
    "lawsuit that mentions a manager": _row("Federal docket (D. Delaware)", "Manager Inc.",
                                            "allegation"),
    "sanctions list copy": _row("OFAC (SDN)", "SOME VESSEL", "sanction_designation"),
    "source nobody listed": _row("New Agency", "Someone Ltd"),
    "unverified row of a good source": _row("Federal Reserve", "Unclear Bank", "unverified"),
}


@pytest.fixture
def conn(tmp_path):
    c = ledger.connect(tmp_path / "work.db")
    c.execute("INSERT INTO institutions (id, display_name, cik) VALUES ('m','Manager Inc.','1')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url, "
              "retrieval_date) VALUES ('A','1','m','N-PX','https://e','2026-01-01')")
    c.execute("INSERT INTO votes (accession, issuer_name, how_voted, shares_voted, meeting_date) "
              "VALUES ('A','EXAMPLE OIL','FOR',1,'2025-05-01')")
    ledger.insert_enforcement(c, GOOD + list(BAD.values()))
    ledger.dedupe_votes(c)
    c.commit()
    return c


WANT = {a.company_name for a in GOOD}


def test_the_sqlite_snapshot_ships_only_listed_sources(conn, tmp_path):
    pub = sqlite3.connect(publish.build_public_snapshot(conn, tmp_path / "p.db"))
    assert {r[0] for r in pub.execute("SELECT company_name FROM enforcement_actions")} == WANT


def test_the_release_files_ship_only_listed_sources(conn, tmp_path):
    db = tmp_path / "work.db"
    engine.build(db, tmp_path / "e.db", {})
    release.build_release(conn, root=tmp_path, version="t", with_parquet=False,
                          engine_path=tmp_path / "e.db", institutions={})
    path = next((tmp_path / "vt" / "facts").glob("enforcement_actions.csv*"))
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt") as fh:
        assert {r["company_name"] for r in csv.DictReader(fh)} == WANT


def test_the_engine_never_joins_penalties_to_a_company_by_name(conn, tmp_path):
    """State Street got Farmers State Bank's penalty, Morgan Stanley got JPMorgan's."""
    engine.build(tmp_path / "work.db", tmp_path / "e.db", {})
    e = engine.Engine(tmp_path / "e.db", tmp_path / "work.db")
    assert "enforcement" not in engine.TOOLS and not hasattr(e, "enforcement")
    assert set(e.company("example")["result"]) == {"proposals", "matching", "shown", "truncated"}


def test_a_live_row_is_never_hidden_by_a_hand_typed_one(conn):
    n = conn.execute("SELECT COUNT(*) FROM enforcement_actions WHERE is_duplicate=1").fetchone()[0]
    assert n == 0 and not hasattr(ledger, "dedupe_enforcement")


FED = """Effective Date,Termination Date,Individual,Individual Affiliation,Banking Organization,Action,URL,Name,Note
2010-05-13,2013-02-01,,,"Example Bancorp, Dayton, Ohio",Written Agreement,/newsevents/x.htm,Press Release,
2001-01-01,,,,"Old Bank, Reno, Nevada",Cease and Desist,DNE,,
2026-12-07,,Jane Roe,"Example Bank, Reno",,Prohibition from Banking,https://www.federalreserve.gov/y.htm,Press Release,
"""


def _fed(monkeypatch, text):
    from types import SimpleNamespace

    from glasshouse.ingest import fed
    monkeypatch.setattr(fed.http, "get", lambda *a, **k: SimpleNamespace(content=(text).encode()))
    return fed.fetch()


def test_the_federal_reserve_reader_links_each_case_and_says_when_it_ended(monkeypatch):
    rows = _fed(monkeypatch, "\ufeff" + FED)
    assert [r.company_name for r in rows] == ["Example Bancorp, Dayton, Ohio",
                                              "Old Bank, Reno, Nevada"]      # no person
    assert rows[0].source_url == "https://www.federalreserve.gov/newsevents/x.htm"
    assert "Terminated 2013-02-01" in rows[0].description
    assert rows[1].source_url.endswith("/supervisionreg/enforcementactions.htm")


def test_a_list_without_the_person_column_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="changed its columns"):
        _fed(monkeypatch, FED.replace("Individual,", "Party,", 1))


def test_an_entry_the_agency_withdrew_is_no_longer_published(conn, tmp_path):
    later = _row("Federal Reserve", "Still Listed Bank")
    later.retrieval_date = "2099-01-01"
    assert ledger.insert_enforcement(conn, [later]) == 1
    assert ledger.insert_enforcement(conn, [later]) == 0
    pub = sqlite3.connect(publish.build_public_snapshot(conn, tmp_path / "p.db"))
    names = {r[0] for r in pub.execute("SELECT company_name FROM enforcement_actions")}
    assert "Still Listed Bank" in names and "Example Bancorp, Dayton, Ohio" not in names


def test_a_penalty_without_a_full_link_cannot_be_recorded():
    for url in ("", "DNE", "/newsevents/x.htm"):
        with pytest.raises(ValueError, match="full source_url"):
            _row("Federal Reserve", "X", url=url)
