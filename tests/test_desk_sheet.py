import json
import re
import sqlite3

from glasshouse import desk_sheet as ds

URL = re.compile(r"https?://[^\s\"'<>]+")


def _draft(slug="demo-v2", n_for=52):
    return {
        "slug": slug, "headline": "Funds backed 52 of 78", "standfirst": "Counts cover 2024.",
        "body": "Para one [c1][c2].\n\nPara two [c3].",
        "claims": [
            {"id": "c1", "text": "a/B climate for", "check": {
                "type": "stat", "tool": "voting_record", "args": {"x": 1}, "path": "p", "equals": n_for}},
            {"id": "c2", "text": "quote v7", "check": {
                "type": "quote", "commitment_id": 7, "text": "will typically support"}},
            {"id": "c3", "text": "AGAINST Acme", "check": {
                "type": "proposal", "proposal_id": 9, "institution": "a", "position": "AGAINST",
                "company": "Acme", "meeting_date": "2026-01-01"}},
            {"id": "c4", "text": "unrelated detail", "check": {
                "type": "stat", "tool": "t", "args": {}, "path": "q", "equals": 3}},
        ],
        "headline_claims": ["c1", "c2", "c3"],
        "limitations": ["Names only; no fund objectives."], "institutions_named": ["a"],
    }


def _db(tmp_path):
    p = tmp_path / "engine.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE policy_versions (commitment_id INTEGER, doc_label, url, captured, wayback_url)")
    c.execute("INSERT INTO policy_versions VALUES (7,'sai','https://sec.example/a.htm','2024-02-28','')")
    c.execute("CREATE TABLE proposals (proposal_id INTEGER, source_url)")
    c.execute("INSERT INTO proposals VALUES (9,'https://sec.example/filing/1')")
    c.commit()
    c.close()
    return p


def _write(d, tmp_path, name, verified=True):
    f = tmp_path / f"{name}.json"
    f.write_text(json.dumps(d))
    f.with_suffix(".report.json").write_text(json.dumps(
        {"verified": verified, "checked_at": "2026-11-29T13:49:01+00:00"}))
    return f


def test_every_key_claim_present_and_non_key_absent(tmp_path):
    out = ds.render(_draft(), engine_db=_db(tmp_path))
    for t in ("a/B climate for", "will typically support", "AGAINST Acme"):
        assert t in out
    assert "unrelated detail" not in out
    assert "Names only; no fund objectives." in out


def test_no_url_absent_from_input(tmp_path):
    db = _db(tmp_path)
    out = ds.render(_draft(), engine_db=db)
    assert set(URL.findall(out)) == {"https://sec.example/a.htm", "https://sec.example/filing/1"}
    bare = ds.render(_draft(), engine_db=tmp_path / "missing.db")
    assert not URL.findall(bare)
    assert "no direct link on file" in bare


def test_diff_lists_changed_values(tmp_path):
    new = _write(_draft("demo-v2", 52), tmp_path, "demo-v2")
    _write(_draft("demo", 49), tmp_path, "demo")
    out = ds.build(new, tmp_path / "s.html", engine_db=_db(tmp_path)).read_text()  # prev auto-found
    assert "What changed since demo" in out
    assert "49" in out and "52" in out and "→" in out


def test_footer_and_verified_status(tmp_path):
    f = _write(_draft(), tmp_path, "demo-v2")
    out = ds.build(f, tmp_path / "s.html").read_text()
    assert ds.FOOTER in out
    assert "last verified 2026-11-29" in out


def test_all_picks_highest_version(tmp_path):
    desk = tmp_path / "desk"
    (desk / "superseded").mkdir(parents=True)
    for n in ("a", "a-v2", "a-v10", "b-2026", "b-2026-v3"):
        _write(_draft(n), desk, n)
    _write(_draft("a-v99"), desk / "superseded", "a-v99")
    cur = ds.current_drafts(desk)
    assert {k: v.name for k, v in cur.items()} == {"a": "a-v10.json", "b-2026": "b-2026-v3.json"}
    assert ds.main(["--all", "--desk-dir", str(desk), "--engine-db", str(tmp_path / "x.db")]) == 0
    assert sorted(p.name for p in (desk / "sheets").glob("*.html")) == ["a.html", "b-2026.html"]


def _stat(i, text, eq, tool="voting_record", args=None):
    return {"id": f"c{i}", "text": text, "check": {
        "type": "stat", "tool": tool, "args": args or {"institution": "blackrock", "theme": "climate"},
        "path": "overall.proposals", "equals": eq}}


def test_stale_label_number_is_flagged_and_record_shown_separately():
    d = _draft()
    d["claims"] = [_stat(1, "BIS climate Jan-Jun 2025: 45 proposals", 41),
                   _stat(2, "dimensional climate 2024-03-01..2025-05-31 overall.proposals", 125)]
    d["headline_claims"] = ["c1", "c2"]
    out = ds.render(d, engine_db=None)
    assert "label is out of date: says 45, record says 41" in out
    assert "record: 41" in out
    assert "says 2024" not in out and "says 2025" not in out and "says 125" not in out


def test_stat_claim_shows_reproducing_command_not_no_link():
    d = _draft()
    d["claims"] = [_stat(1, "plain label", 7, args={"institution": "blackrock", "since": "2025-01-01"})]
    d["headline_claims"] = ["c1"]
    out = ds.render(d, engine_db=None)
    assert "glasshouse ask voting_record institution=blackrock since=2025-01-01" in out
    assert "no direct link on file" not in out


def test_key_claims_capped_at_12_with_remainder_line():
    d = _draft()
    d["claims"] = [_stat(i, f"label {i}", i) for i in range(1, 31)]
    d["headline_claims"] = [f"c{i}" for i in range(1, 31)]
    out = ds.render(d, engine_db=None)
    assert out.count('class="claim"') == 12
    assert "18 more checked claims: see the draft" in out
    assert "label 12" in out and "label 13" not in out
