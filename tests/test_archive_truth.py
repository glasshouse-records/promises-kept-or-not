"""The policy archive must not lose, invent or silently stop (audit 2026-12-23)."""

from types import SimpleNamespace

import pytest

from glasshouse import engine, ledger
from glasshouse.ingest import commitments as cm
from glasshouse.ingest import sai_appendix as sai

A = ("We expect companies to disclose climate transition plans and emissions targets. "
     "Directors should attend meetings regularly. Proxy voting decisions follow this policy. ") * 5
B = A.replace("We expect companies to disclose", "We may consider whether companies disclose")
JUNK = {
    "captcha": "<html><title>Just a moment</title>Checking your browser before accessing. "
               "Enable JavaScript and cookies to continue.",
    "login": "<html><title>Sign in</title>Enter your username and password. Forgot password?",
    "soft 404": "<html><title>Oops</title>We can't find what you were looking for. Go home.",
    "maintenance": "<html><title>Back soon</title>Our website is down for scheduled maintenance.",
}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "COMMITMENTS_DIR", tmp_path / "commitments")
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m','Manager')")
    return c


def _page(text):
    return f"<html><body><p>{text}</p></body></html>".encode()


def _live(conn, monkeypatch, content, doc=None, **headers):
    monkeypatch.setattr(cm.http, "get", lambda *a, **k: SimpleNamespace(
        content=content, headers={"Content-Type": "text/html", **headers}))
    docs = [{"label": "p", "url": "https://m.example/p", **(doc or {})}]
    return cm.fetch_live(conn, {"m": {"commitments": docs}})


def _snap(conn, text, day):
    return cm.record_snapshot(conn, "m", "p", "https://m.example/p", _page(text), "text/html",
                              retrieval_date=day)


def test_a_policy_that_returns_to_an_earlier_wording_is_a_new_version(conn, tmp_path):
    assert _snap(conn, A, "2026-01-01") and _snap(conn, B, "2026-02-01")
    assert _snap(conn, A, "2026-03-01")
    assert not _snap(conn, A, "2026-03-02")
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {})
    e = engine.Engine(tmp_path / "e.db", tmp_path / "l.db")
    got = [e.policy_in_force("m", d)["result"]["versions"][0]["captured"]
           for d in ("2026-01-15", "2026-02-15", "2026-03-15")]
    assert got == ["2026-01-01", "2026-02-01", "2026-03-01"]


def _three(conn, tmp_path, *dated):
    for i, (day, text, written) in enumerate(dated):
        _snap(conn, text, day)
        conn.execute("UPDATE commitments SET doc_created_at=? WHERE id=(SELECT MAX(id) FROM commitments)",
                     (written,))
    conn.commit()
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {})
    return engine.Engine(tmp_path / "e.db", tmp_path / "l.db")


def test_an_older_edition_at_an_old_address_never_replaces_the_newer_one(conn, tmp_path):
    """GMO: the edition of 2026-01-07 was public from 2026-01-28; the old address still showed that
    of 2025-02-24 on 2026-03-03, and stood as the policy in force from then on."""
    e = _three(conn, tmp_path, ("2026-01-28", B, "2026-01-07"), ("2026-03-03", A, "2025-02-24"))
    got = e.policy_in_force("m", "2026-05-15")["result"]["versions"]
    assert [v["captured"] for v in got] == ["2026-01-28"]
    said = e.say_vs_do("m", "climate")["result"]
    assert [(v["in_force_from"], v["in_force_until"]) for v in said] == [("2026-01-28", None)]


def test_a_newer_edition_that_cannot_be_read_ends_the_older_one(conn, tmp_path):
    """Principal: the edition written 2025-05-20 could not be read, and all votes of that summer
    stood against the edition of 2024."""
    e = _three(conn, tmp_path, ("2025-04-01", A, "2024-04-24"), ("2025-05-30", "", "2025-05-20"))
    r = e.policy_in_force("m", "2025-06-15")
    assert r["result"]["none_in_force"] and any("cannot be read" in c for c in r["caveats"])
    assert e.policy_in_force("m", "2025-05-15")["result"]["versions"]
    said = e.say_vs_do("m", "climate")
    assert said["result"][0]["in_force_until"] == "2025-05-30"
    assert any("cannot be read" in c for c in said["caveats"])


def test_an_older_copy_of_the_same_text_adds_nothing(conn):
    _snap(conn, A, "2026-01-01")
    assert not cm.record_snapshot(conn, "m", "p", "https://m.example/p", _page(A), "text/html",
                                  wayback_timestamp="20251201000000")


@pytest.mark.parametrize("kind", JUNK)
def test_a_page_that_is_not_the_policy_is_held_back_and_kept(conn, monkeypatch, tmp_path, kind):
    _snap(conn, A, "2026-01-01")
    assert "m/p" not in _live(conn, monkeypatch, JUNK[kind].encode())
    assert conn.execute("SELECT COUNT(*) FROM commitments").fetchone()[0] == 1
    outcome, detail = conn.execute(
        "SELECT outcome, detail FROM capture_attempts ORDER BY id DESC").fetchone()
    assert outcome in ("needs_review", "failed")
    if outcome == "needs_review":       # the bytes cannot be fetched again: they are kept
        assert list((tmp_path / "commitments" / "held-back").glob("m__p__*"))


def test_a_real_rewrite_is_still_recorded(conn, monkeypatch):
    _snap(conn, A, "2026-01-01")
    assert _live(conn, monkeypatch, _page(B)) == {"m/p": 1}


def test_a_reviewed_page_can_be_accepted_by_its_fingerprint(conn, monkeypatch):
    import hashlib
    _snap(conn, A, "2026-01-01")
    page = _page("An entirely different short statement about something else.")
    sha = hashlib.sha256(page).hexdigest()
    assert _live(conn, monkeypatch, page, {"accepted_captures": [sha]}) == {"m/p": 1}


def test_one_broken_document_does_not_stop_the_others(conn, monkeypatch):
    real, seen = cm.record_snapshot, []

    def flaky(c, inst, label, *a, **k):
        seen.append(label)
        if label == "p":
            raise OSError("disk says no")
        return real(c, inst, label, *a, **k)

    monkeypatch.setattr(cm, "record_snapshot", flaky)
    monkeypatch.setattr(cm.http, "get", lambda *a, **k: SimpleNamespace(
        content=_page(A), headers={"Content-Type": "text/html"}))
    docs = [{"label": x, "url": f"https://m.example/{x}"} for x in ("p", "q")]
    assert cm.fetch_live(conn, {"m": {"commitments": docs}}) == {"m/q": 1}
    assert conn.execute("SELECT outcome FROM capture_attempts WHERE doc_label='p'"
                        ).fetchone()[0] == "failed"


# ---- fund documents on EDGAR

def _sai(conn, monkeypatch, start="PROXY POLICY", fail=()):
    filings = [SimpleNamespace(filing_date=f"202{n}-04-01", accession_number=f"A{n}",
                               primary_document="d.htm", directory_url=f"https://sec/A{n}")
               for n in (4, 5, 6)]
    monkeypatch.setattr(sai.edgar, "list_filings", lambda *a, **k: filings)

    def get(url, **k):
        if any(f in url for f in fail):
            raise OSError("no network")
        n = url.split("/")[3][1]
        return SimpleNamespace(content=f"<p>PROXY POLICY</p><p>{A} Edition {n}.</p>"
                                       f"<p>END OF POLICY</p>".encode())
    monkeypatch.setattr(sai.http, "get", get)
    cfg = {"cik": 1, "start": start, "end": "END OF POLICY"}
    return sai.fetch_sai_appendices(conn, {"m": {"commitments": [
        {"label": "s", "sai_appendix": cfg}]}})


def _versions(conn):
    return conn.execute("SELECT COUNT(*) FROM commitments WHERE superseded=0").fetchone()[0]


def test_a_typo_in_the_settings_keeps_the_history(conn, monkeypatch):
    _sai(conn, monkeypatch)
    assert _versions(conn) == 3
    _sai(conn, monkeypatch, start="PROXY POLCY")
    assert _versions(conn) == 3
    assert "kept" in conn.execute("SELECT detail FROM capture_attempts ORDER BY id DESC"
                                  ).fetchone()[0]


def test_a_failed_download_during_a_reread_keeps_the_history(conn, monkeypatch):
    _sai(conn, monkeypatch)
    _sai(conn, monkeypatch, start=r"PROXY\s+POLICY", fail=("A5",))
    assert _versions(conn) == 3
    _sai(conn, monkeypatch, start=r"PROXY\s+POLICY")          # and the next run completes it
    assert _versions(conn) == 3


def test_a_filing_without_the_section_is_reported(conn, monkeypatch):
    from glasshouse import doctor
    _sai(conn, monkeypatch, start="NOT THERE")
    assert len(doctor.sai_needs_review(conn)) == 3
