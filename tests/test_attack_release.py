"""What must never become a public release, whoever or whatever put it there (audit 2026-12)."""

import gzip
import hashlib
import json
import sqlite3

import pytest
import yaml

from glasshouse import dataset, engine, explorer, ledger, publish, release

PUBLISHED = explorer.PUBLISHED
UNFIT = release.unfit                     # conftest switches the check off for the mini ledgers
REGISTRY = {"m": {"display_name": "M", "npx_ciks": [{"cik": "1", "name": "M Funds"}],
                  "voting_scope_notes": ["Some funds are voted by a sub-adviser."],
                  "commitments": [{"label": "p", "url": "https://m.example/p"}]}}
CLEAN = {"commit": "a" * 40, "dirty": False}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "unfit", UNFIT)
    monkeypatch.setattr(dataset, "git_state", lambda *a: dict(CLEAN))
    c = ledger.connect(tmp_path / "l.db")
    text = b"We vote on climate proposals case by case. We vote for independent directors."
    f = tmp_path / "commitments" / "p.txt"
    f.parent.mkdir()
    f.write_bytes(text)
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m','M')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url, retrieval_date, "
              "period_of_report) VALUES ('A','1','m','N-PX','https://www.sec.gov/A','2026-09-01','2026-06-30')")
    c.execute("INSERT INTO votes (accession, issuer_name, how_voted, shares_voted, vote_source, "
              "vote_description, meeting_date) VALUES ('A','ACME','FOR',10,'SECURITY HOLDER',"
              "'Report on climate','2026-05-01')")
    c.execute("INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, sha256, "
              "content_path, content_type) VALUES ('m','p','https://m.example/p','2026-01-01',?,?,'text/plain')",
              (hashlib.sha256(text).hexdigest(), str(f)))
    ledger.insert_enforcement(c, [ledger.EnforcementAction(
        agency="Federal Reserve", company_name="Example Bank", action_date="2020-01-01",
        resolution_type="administrative_action", primary_ref="FRB-1",
        source_url="https://www.federalreserve.gov/x.htm")])
    c.commit()
    ledger.dedupe_votes(c)
    return c


def _build(conn, tmp_path, registry=REGISTRY, fresh=True):
    ep = tmp_path / "engine.db"
    if fresh:
        engine.build(tmp_path / "l.db", ep, registry)
    return release.build_release(conn, root=tmp_path / "rel", version="t", engine_path=ep,
                                 institutions=registry)


def _bundle(tmp_path):
    return {f.name: f.read_bytes() for f in (tmp_path / "rel" / "vt").rglob("*") if f.is_file()}


@pytest.mark.parametrize("shares", [True, False])
def test_a_filing_of_a_shared_trust_says_that_it_does_not_name_the_votes_owner(conn, tmp_path, shares):
    """216 filings stand under GQG; nearly all hold only votes of other firms' funds."""
    import pyarrow.parquet as pq

    entry = {"cik": "1", "name": "M Funds", **({"shared_trust": True, "series_adviser": {
        "S000000001": [{"key": "M", "from": "2020-01-01"}]}} if shares else {})}
    conn.execute("UPDATE votes SET vote_series = 'S000000001'")
    conn.commit()
    _build(conn, tmp_path, {"m": {**REGISTRY["m"], "npx_ciks": [entry]}})
    out = tmp_path / "rel" / "vt"
    assert pq.read_table(out / "facts" / "filings.parquet")["shared_trust"].to_pylist() == [int(shares)]
    fields = {f["name"]: f["description"] for r in json.loads((out / "datapackage.json").read_text())["resources"]
              if r["name"] == "filings" for f in r["schema"]["fields"]}
    assert "votes.institution_id" in fields["shared_trust"]


def test_the_coverage_list_says_who_cast_the_votes(conn, tmp_path):
    """All votes under WisdomTree are those of outside advisers; the list gave one total."""
    assert [dataset.voter_kind(k) for k in ("BIS", "EXTERNAL", "UNRESOLVED", "UNDATED", "unlabelled", None)] == [
        "named_adviser", "outside_adviser", "not_established", "not_established", "not_established", "not_split"]
    entry = {"cik": "1", "name": "M Funds", "adviser_key_history": [{"key": "EXTERNAL", "from": "2020-01-01"}]}
    _build(conn, tmp_path, {"m": {**REGISTRY["m"], "npx_ciks": [entry]}})
    out = tmp_path / "rel" / "vt"
    row = json.loads((out / "COVERAGE.json").read_text())[0]
    assert row["votes_by_voter"] == {"outside_adviser": row["votes"]}
    assert "| outside adviser 100% |" in (out / "DATASHEET.md").read_text()
    assert dataset._voters_note({"votes": 100_000, "votes_by_voter": {
        "named_adviser": 99_999, "outside_adviser": 1}}) == "named adviser 99.9%, outside adviser 0.1%"


def test_a_sound_ledger_is_released(conn, tmp_path):
    assert UNFIT(conn) == []
    _build(conn, tmp_path)
    assert {"votes.parquet", "MANIFEST.sha256"} <= set(_bundle(tmp_path))
    assert [p.name for p in (tmp_path / "rel").iterdir()] == ["vt"]


DAMAGE = {
    "votes is empty": "DELETE FROM votes",
    "filings is empty": "DELETE FROM filings",
    "tables are missing: commitments": "DROP TABLE commitments",
    "web address": "UPDATE filings SET source_url='file:///Users/x/a.htm'",
    "address as its source": "UPDATE commitments SET url=''",
    "could be a person": "UPDATE enforcement_actions SET company_name='Smith, John A.'",
    "commitments_custody": "UPDATE commitments SET sha256='0'",
}


@pytest.mark.parametrize("why", DAMAGE)
def test_damaged_data_is_refused_and_the_last_bundle_stays(conn, tmp_path, why):
    _build(conn, tmp_path)
    before = _bundle(tmp_path)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute(DAMAGE[why])
    conn.commit()
    with pytest.raises(release.UnfitDataError, match=why):
        _build(conn, tmp_path, fresh=False)
    assert _bundle(tmp_path) == before


@pytest.mark.parametrize("git", [{"commit": "unknown", "dirty": None}, {"commit": "a" * 40, "dirty": True}])
def test_a_release_names_the_code_that_really_made_it(conn, tmp_path, monkeypatch, git):
    monkeypatch.setattr(dataset, "git_state", lambda *a: git)
    with pytest.raises(release.UnfitDataError, match="commit"):
        _build(conn, tmp_path)


@pytest.mark.parametrize("note", ["see /Users/someone/notes.txt", "ask jane@example.org", "call +41 79 555 12 34",
                                  "file:///tmp/x", "http://localhost:8001/x", "JANE@EXAMPLE.ORG",
                                  "Tel. 079 555 12 34", "0041 79 555 12 34", "+41-79-555-12-34", "(212) 555-0199",
                                  "/Volumes/JaneDoe/x", "/private/var/folders/ab", "~/Documents/tax.pdf",
                                  "Mac-of-Jane.local", "http://192.168.1.20/x"])
def test_private_text_stops_the_release_and_the_last_bundle_stays(conn, tmp_path, note):
    _build(conn, tmp_path)
    before = _bundle(tmp_path)
    reg = json.loads(json.dumps(REGISTRY))
    reg["m"]["voting_scope_notes"].append(note)
    with pytest.raises(release.UnfitDataError, match="private text"):
        _build(conn, tmp_path, reg)
    assert _bundle(tmp_path) == before
    assert [p.name for p in (tmp_path / "rel").iterdir()] == ["vt"]


def test_private_text_is_found_in_a_big_packed_table_too(tmp_path):
    ordinary = ("Amend article 2443, paragraph 13 (Smith & Co. 2024-05-16)",
                "https://www.sec.gov/Archives/edgar/data/1593547/000113542826000212/x.xml",
                "https://cdn.example.com/Proxy+Voting+Policy+2021.pdf", "SECTION 188(1)(F), RULE 15(3)(B)",
                "0001135428-26-000212", "Local government", "CNPJ 10.215.988.0001-60", "process 00322861 160 2013", "+20.5% to 2,000,000 shares")
    for name, last in (("clean", ""), ("dirty", "jane@example.org")):
        (tmp_path / name).mkdir()
        with gzip.open(tmp_path / name / "votes.csv.gz", "wt") as f:
            f.write("\n".join([*ordinary * 1000, last]))
    assert release.private_text(tmp_path / "clean") == []
    assert release.private_text(tmp_path / "dirty") == ["votes.csv.gz:9001 'jane@example.org'"]


def test_a_published_version_is_never_built_again(conn, tmp_path, monkeypatch):
    _build(conn, tmp_path)
    before = _bundle(tmp_path)
    (tmp_path / "published.yaml").write_text('t: "0123"\n')
    monkeypatch.setattr(explorer, "PUBLISHED", tmp_path / "published.yaml")
    with pytest.raises(release.UnfitDataError, match="new version"):
        _build(conn, tmp_path)
    assert _bundle(tmp_path) == before
    assert "2026-12-05" in yaml.safe_load(PUBLISHED.read_text())


def test_filings_with_shifted_dates_stop_the_release(conn, tmp_path):
    engine.build(tmp_path / "l.db", tmp_path / "engine.db", REGISTRY)
    db = sqlite3.connect(tmp_path / "engine.db")
    db.execute("UPDATE meta SET value='0001-24-1' WHERE key='shifted_filings'")
    db.commit()
    with pytest.raises(release.UnfitDataError, match="0001-24-1"):
        _build(conn, tmp_path, fresh=False)


def test_filings_with_mixed_up_labels_stop_the_release(conn, tmp_path):
    engine.build(tmp_path / "l.db", tmp_path / "engine.db", REGISTRY)
    db = sqlite3.connect(tmp_path / "engine.db")
    db.execute("UPDATE meta SET value='0001-26-1' WHERE key='mislabelled_filings'")
    db.commit()
    with pytest.raises(release.UnfitDataError, match="0001-26-1"):
        _build(conn, tmp_path, fresh=False)


@pytest.mark.parametrize("edit", [
    "UPDATE votes SET issuer_name='GLOBEX'", "UPDATE votes SET meeting_date='04/09/2026'",
    "UPDATE votes SET vote_description='Elect Mary Roe'", "UPDATE votes SET cusip='999999999'",
    "UPDATE votes SET vote_source='ISSUER' WHERE vote_source='SECURITY HOLDER'"])
def test_a_decision_never_says_other_than_the_vote_it_stands_on(conn, tmp_path, edit):
    """A filing read again keeps its line numbers: the bundle said GLOBEX in one file, ACME in another."""
    _build(conn, tmp_path)
    conn.execute(edit)
    conn.commit()
    with pytest.raises(release.UnfitDataError, match="engine build"):
        _build(conn, tmp_path, fresh=False)


@pytest.mark.parametrize("edit", [
    "UPDATE votes SET how_voted='AGAINST'", "UPDATE votes SET shares_voted=11",
    "UPDATE filings SET period_of_report='2025-06-30'", "UPDATE commitments SET superseded=1"])
def test_an_index_built_before_an_edit_in_place_is_stale(conn, tmp_path, edit):
    _build(conn, tmp_path)
    conn.execute(edit)
    conn.commit()
    eng = release._engine_ro(tmp_path / "engine.db")
    with pytest.raises(release.StaleEngineError, match="stale"):
        release.check_engine_current(conn, eng)


def test_a_penalty_list_read_only_in_part_stops_the_release(conn, tmp_path):
    """The table shows only what the last read of a list still held. After a read that only added new
    cases that would be 4 of 1,564 (found in the trial release of 2026-12-24)."""
    def case(name, day):
        return ledger.EnforcementAction(
            "Federal Reserve", f"{name} Bank, N.A.", "administrative_action", "https://www.federalreserve.gov/a.htm",
            action_date="2020-01-01", primary_ref=name, retrieval_date=day)
    ledger.insert_enforcement(conn, [case("First", "2026-06-11"), case("Second", "2026-11-17")])
    with pytest.raises(release.UnfitDataError, match="ingest enforcement"):
        _build(conn, tmp_path)
    ledger.replace_enforcement_list(conn, "Federal Reserve", [case("First", "2026-12-24"), case("Second", "2026-12-24")])
    _build(conn, tmp_path)


def test_the_tables_checked_are_the_tables_published():
    assert {"institutions", "filings", "votes", "commitments", "enforcement_actions"} <= set(publish.PUBLIC_TABLES)
