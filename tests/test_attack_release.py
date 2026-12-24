"""What must never become a public release, whoever or whatever put it there (audit 2026-12)."""

import hashlib
import json

import pytest

from glasshouse import dataset, engine, ledger, publish, release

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
                                  "file:///tmp/x", "http://localhost:8001/x"])
def test_private_text_stops_the_release_and_the_last_bundle_stays(conn, tmp_path, note):
    _build(conn, tmp_path)
    before = _bundle(tmp_path)
    reg = json.loads(json.dumps(REGISTRY))
    reg["m"]["voting_scope_notes"].append(note)
    with pytest.raises(release.UnfitDataError, match="private text"):
        _build(conn, tmp_path, reg)
    assert _bundle(tmp_path) == before
    assert [p.name for p in (tmp_path / "rel").iterdir()] == ["vt"]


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


def test_the_tables_checked_are_the_tables_published():
    assert {"institutions", "filings", "votes", "commitments", "enforcement_actions"} <= set(publish.PUBLIC_TABLES)
