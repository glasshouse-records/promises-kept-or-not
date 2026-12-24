"""The disclosure boundary: a public snapshot holds publishable rows only."""

import sqlite3

import pytest

from glasshouse import ledger, publish


@pytest.fixture
def conn(tmp_path):
    c = ledger.connect(tmp_path / "work.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('blackrock','BlackRock Inc.')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url, "
              "retrieval_date) VALUES ('ACC-1','1','blackrock','N-PX','u','d')")
    for dup in (0, 1):
        c.execute("INSERT INTO votes (accession, issuer_name, how_voted, shares_voted, "
                  "is_duplicate) VALUES ('ACC-1','AMAZON','AGAINST',1000,?)", (dup,))
    c.execute("CREATE TABLE findings (id INTEGER PRIMARY KEY, status TEXT, payload TEXT)")
    c.execute("INSERT INTO findings (status, payload) VALUES ('approved', 'old lead')")
    c.commit()
    return c


def test_snapshot_excludes_operator_tables(conn, tmp_path):
    dest = publish.build_public_snapshot(conn, tmp_path / "pub.db")
    pub = sqlite3.connect(dest)
    tables = {r[0] for r in pub.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for t in publish.OPERATOR_ONLY:
        assert t not in tables, f"{t} leaked into the public snapshot"
    assert "votes" in tables and "enforcement_actions" in tables
    assert "findings" not in tables      # retired lead table of older ledgers
    assert pub.execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 1   # duplicate excluded
