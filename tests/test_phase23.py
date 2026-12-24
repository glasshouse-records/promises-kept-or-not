"""Tests for vote divergence (Phase 3 class b), the commitments ledger
(Phase 2), and the diff engine."""

import pytest

from glasshouse import ledger
from glasshouse.ingest import commitments


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(commitments, "COMMITMENTS_DIR", tmp_path / "commitments")
    return ledger.connect(tmp_path / "test.db")


def _vote(conn, issuer, how, shares, desc="Report on human rights due diligence",
          cusip="68389X105", acc="ACC-1"):
    conn.execute(
        "INSERT OR IGNORE INTO filings (accession, cik, form_type, source_url, retrieval_date) "
        "VALUES (?, '1100663', 'N-PX', 'https://sec.gov/x', '2026-06-11')", (acc,))
    conn.execute(
        "INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, "
        "how_voted, shares_voted, management_recommendation) "
        "VALUES (?, ?, ?, '2024-11-15', ?, ?, ?, 'AGAINST')",
        (acc, issuer, cusip, desc, how, shares))


def test_commitment_versioning_is_content_addressed(conn):
    conn.execute("INSERT INTO institutions (id, display_name) VALUES ('blackrock', 'BlackRock Inc.')")
    v1 = commitments.record_snapshot(conn, "blackrock", "stewardship", "https://x/p.pdf",
                                     b"we are committed to anti-corruption", "application/pdf")
    again = commitments.record_snapshot(conn, "blackrock", "stewardship", "https://x/p.pdf",
                                        b"we are committed to anti-corruption", "application/pdf")
    v2 = commitments.record_snapshot(conn, "blackrock", "stewardship", "https://x/p.pdf",
                                     b"we are committed to engagement", "application/pdf")
    assert v1 is True and again is False and v2 is True

    edits = commitments.policy_edits(conn)
    assert len(edits) == 1
    assert edits[0]["n_versions"] == 2
    # Both versions' bytes must be on disk for diffing/quoting.
    from pathlib import Path
    for v in edits[0]["versions"]:
        assert Path(v["content_path"]).exists()


def test_wayback_versions_kept_distinct_from_live(conn):
    conn.execute("INSERT INTO institutions (id, display_name) VALUES ('blackrock', 'BlackRock Inc.')")
    same = b"identical bytes"
    live = commitments.record_snapshot(conn, "blackrock", "stewardship", "https://x/p.pdf", same)
    wb = commitments.record_snapshot(conn, "blackrock", "stewardship", "https://x/p.pdf", same,
                                     wayback_timestamp="20240101000000")
    assert live is True and wb is True  # same content, different provenance — both kept
