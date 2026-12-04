"""The public site must never turn scraped text into executable markup.

Every string on the site that came from outside — an institution name, an
issuer name, a ballot item, a policy quote, an enforcement record — is
untrusted. A hostile or merely malformed source value (a ballot item that
contains `<script>`, a company name with a quote and an event handler) must
come out as visible text, never as a live tag. AI-written HTML templating is
weakest exactly here (XSS defences pass ~18% of the time in vendor tests), so
this is checked mechanically rather than by review.
"""

import json

import pytest

from glasshouse import events, firststone, ledger, outreach, site

# A distinct marker in each payload so a failure says which field leaked.
PAYLOADS = {
    "institution": '<script>alert("inst")</script>',
    "issuer": '"><img src=x onerror=alert("issuer")>',
    "ballot": "<svg onload=alert('ballot')>Report on greenhouse gas emissions",
    "policy": "<iframe src=javascript:alert('policy')></iframe> climate risk oversight",
    "enforcement": "<script>alert('enf')</script> Corp",
    "finding": "<script>alert('finding')</script>",
}
LIVE_MARKUP = ("<script>alert", "<img src=x", "<svg onload", "<iframe src=javascript")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(outreach, "OUTBOX_DIR", tmp_path / "outbox")
    monkeypatch.setattr(events, "ALERTS_DIR", tmp_path / "alerts")
    monkeypatch.setattr(firststone, "NEWSROOM_DIR", tmp_path / "newsroom")
    return ledger.connect(tmp_path / "test.db")


def _seed_hostile(conn, tmp_path):
    conn.execute("INSERT INTO institutions (id, display_name) VALUES ('evil', ?)",
                 (PAYLOADS["institution"],))
    for i, sha in enumerate(("a" * 64, "b" * 64)):
        p = tmp_path / f"{sha[:6]}.txt"
        body = ("We vote on shareholder proposals case by case. " * 20
                + (PAYLOADS["policy"] if i == 0 else ""))
        p.write_text(body)
        conn.execute(
            "INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, "
            "sha256, content_path, content_type, size_bytes, wayback_timestamp) "
            "VALUES ('evil','stewardship','https://x/p.pdf',?,?,?,'text/plain',1,?)",
            ("2026-06-01", sha, str(p), "20230101000000" if i == 0 else ""))
    conn.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url, "
                 "retrieval_date) VALUES ('ACC','1','evil','N-PX','https://e','2025-01-01')")
    conn.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, "
                 "vote_description, how_voted, shares_voted, is_duplicate) VALUES "
                 "('ACC',?,'C1','05/21/2024',?,'AGAINST',5000,0)",
                 (PAYLOADS["issuer"], PAYLOADS["ballot"]))
    conn.execute("INSERT INTO enforcement_actions (agency, company_name, action_date, "
                 "resolution_type, description, source_url, retrieval_date) VALUES "
                 "('SEC',?,'2026-01-01','civil_settlement',?,'https://sec.gov/x','2026-01-02')",
                 (PAYLOADS["enforcement"], PAYLOADS["enforcement"]))
    # The frozen citation chain of an approved finding, every text field hostile.
    payload = {"institution_id": "evil", "theme": PAYLOADS["finding"],
               "issuer_name": PAYLOADS["issuer"], "commitment_quote": PAYLOADS["policy"],
               "doc_label": PAYLOADS["finding"], "doc_version": "1", "doc_sha256": "a" * 64,
               "doc_url": "https://x/p.pdf", "how_voted": PAYLOADS["finding"],
               "shares_voted": 5000, "vote_description": PAYLOADS["ballot"],
               "meeting_date": "2024-05-21", "accession": "ACC", "cusip": "C1"}
    conn.execute("INSERT INTO findings (fingerprint, theme, institution_id, status, "
                 "reviewer_note, reviewed_date, payload) VALUES "
                 "('fp1','climate','evil','approved',?,'2026-06-02',?)",
                 (PAYLOADS["finding"], json.dumps(payload)))
    conn.commit()


def test_no_scraped_text_reaches_the_site_as_live_markup(conn, tmp_path):
    _seed_hostile(conn, tmp_path)
    firststone.run(conn, min_votes=1, top_n=2)
    out = tmp_path / "_site"
    site.build(conn, out)

    pages = sorted(p for p in out.rglob("*") if p.suffix in {".html", ".xml"})
    assert pages
    leaks = [f"{p.name}: {m}" for p in pages for m in LIVE_MARKUP if m in p.read_text()]
    assert not leaks, "unescaped scraped text on the public site:\n" + "\n".join(leaks)
    # The payloads are not dropped either: they are shown, escaped, as text.
    every = "".join(p.read_text() for p in pages)
    assert "&lt;script&gt;alert" in every
