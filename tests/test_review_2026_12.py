"""Faults planted by the reviewer of 2026-12-29 that no test noticed. Each test fails when its rule is
removed or weakened."""

import pytest
import test_attack_release as rel
import test_attack_votes as votes

from glasshouse import engine, ledger, release, story
from glasshouse.ingest import commitments as cm

conn, w = rel.conn, votes.w                     # fixtures


# ---------------------------------------------------------------- no real vote vanishes

def test_a_split_vote_with_equal_shares_keeps_both_sides(w):
    w.filing("O")
    w.vote("O", "FOR")
    w.vote("O", "AGAINST")
    assert sorted(v[2] for v in w.counted()) == ["AGAINST", "FOR"]


def test_an_amendment_with_fewer_lines_of_a_meeting_leaves_the_missing_one(w):
    w.filing("O")
    w.filing("P", "N-PX/A", "2026-09-28")
    for k in range(4):
        w.vote("O", "FOR", text=f"Item {k}")
        if k < 3:
            w.vote("P", "FOR", text=f"Item {k}")
    assert sorted(v[0] for v in w.counted()) == ["O", "P", "P", "P"]


def test_a_second_original_never_replaces_the_first(w):
    w.filing("O")
    w.filing("Q", day="2026-09-02")
    w.filing("P", "N-PX/A", "2026-09-28")
    w.vote("O", "AGAINST", shares=900)
    w.vote("Q", "FOR", shares=100)
    w.vote("P", "FOR", text="Elect X")
    assert sorted(v[0] for v in w.counted()) == ["O", "P", "Q"]


# ---------------------------------------------------------------- the policy of the very day

def _policies(tmp_path, monkeypatch, *pages):
    monkeypatch.setattr(cm, "COMMITMENTS_DIR", tmp_path / "commitments")
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m', 'M')")
    for day, text in pages:
        page = f"<html><body><p>{text}</p></body></html>"
        assert cm.record_snapshot(c, "m", "p", "https://m.example/p", page.encode(), "text/html", retrieval_date=day)
    c.commit()
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {})
    return engine.Engine(tmp_path / "e.db", tmp_path / "l.db")


def test_an_edition_is_in_force_on_the_day_it_was_captured(tmp_path, monkeypatch):
    e = _policies(tmp_path, monkeypatch, *[(day, " ".join(
        f"We will vote for {word} proposals of kind {k} after a careful review." for k in range(12)))
        for day, word in (("2026-01-01", "climate"), ("2026-02-01", "diversity"))])
    for day in ("2026-01-01", "2026-02-01"):
        assert [v["captured"] for v in e.policy_in_force("m", day)["result"]["versions"]] == [day]


def test_a_document_that_was_never_readable_is_no_crash(tmp_path, monkeypatch):
    e = _policies(tmp_path, monkeypatch, ("2026-01-01", "Policy"))
    assert e.policy_in_force("m", "2026-02-01")["result"]["none_in_force"]


# ---------------------------------------------------------------- which way a proposal points

def _b(i, voter, position, title, day="2025-05-01", company="ACME"):
    return engine.ballot_to_judge(i, voter, position, ",climate,", title, "", company, day,
                                  f"{company}|{day}|{engine.norm(title)}")


def _history(n, yes, voters):
    """Every voter backed `yes` of `n` earlier climate proposals."""
    return [_b(1000 + k * 100 + j, f"v{k}", "FOR" if j < yes else "AGAINST", "Report on climate risk",
               f"2024-{1 + j % 12:02d}-{1 + j // 12:02d}", f"C{j}") for k in range(voters) for j in range(n)]


def _unclear(ballots):
    return {i for i in engine.unclear_directions(ballots) if i < 1000}


@pytest.mark.parametrize("backed, unclear", [(3, True), (4, False)])
def test_fewer_than_one_in_five_usual_supporters_make_an_item_unclear(backed, unclear):
    item = [_b(k, f"v{k}", "FOR" if k < backed else "AGAINST", "Climate policy review") for k in range(20)]
    assert _unclear(_history(30, 25, 20) + item) == (set(range(20)) if unclear else set())


@pytest.mark.parametrize("record, counts", [((8, 7), False), ((30, 25), True)])
def test_a_handful_of_votes_makes_no_usual_supporter(record, counts):
    item = [_b(k, f"v{k}", "AGAINST", "Climate policy review") for k in range(6)]
    assert bool(_unclear(_history(*record, 6) + item)) is counts


def test_a_question_about_costs_is_not_a_plain_request_for_more():
    item = [_b(k, f"v{k}", "AGAINST", "Report on the costs of Paris-aligned targets") for k in range(6)]
    assert _unclear(_history(30, 25, 6) + item) == set(range(6))
    item = [_b(k, f"v{k}", "AGAINST", "Report on Paris-aligned targets") for k in range(6)]
    assert _unclear(_history(30, 25, 6) + item) == set()


def test_an_unjudged_wording_at_a_doubtful_meeting_is_unclear_too():
    item = [_b(k, f"v{k}", "AGAINST", "Audit of climate policies") for k in range(6)]
    other = _b(50, "other", "AGAINST", "Shareholder question about warming measures of the bank")
    assert _unclear([*_history(30, 25, 6), *item, other]) == {*range(6), 50}
    assert _unclear([*_history(30, 25, 6), other]) == set()


# ---------------------------------------------------------------- what stops a release or a story

def test_a_release_really_compares_its_coverage_list(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(release.dataset, "coverage", lambda *a: [{"institution_id": "m", "votes": 5}])
    with pytest.raises(release.UnfitDataError, match="m: 5 listed, 1 in the file"):
        rel._build(conn, tmp_path)


def test_a_list_of_signers_that_anybody_may_change_signs_nothing(tmp_path, monkeypatch):
    signers, final = tmp_path / "signers", tmp_path / "final.html"
    for f in (signers, final, tmp_path / "final.html.sig"):
        f.write_text("x")
    monkeypatch.setattr(story, "SIGNERS", signers)
    ran = []
    monkeypatch.setattr(story.subprocess, "run", lambda *a, **k: ran.append(a) or type("R", (), {"returncode": 0}))
    assert not story._signed(final) and not ran
    monkeypatch.setattr(story, "_system_owned", lambda p: True)
    assert story._signed(final)


def test_an_error_page_that_talks_of_voting_is_not_the_policy(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    text = "Our proxy voting policy covers directors, pay and shareholder proposals. " * 12
    page = "<html><head><title>{}</title></head><body>" + text + "</body></html>"
    say = [cm.not_the_policy(c, "m", "p", page.format(t).encode(), "text/html", "https://m.example/p")
           for t in ("Page not found", "Proxy voting policy")]
    assert "error page" in say[0] and not say[1]


def test_no_story_is_told_about_votes_nobody_is_on_record_for(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m', 'M')")
    for acc, cik in (("A", "1"), ("B", "2")):
        c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, filing_date, period_of_report,"
                  " source_url, retrieval_date) VALUES (?, ?, 'm', 'N-PX', '2025-08-28', '06/30/2025', "
                  "'https://e', '2026-01-01')", (acc, cik))
        c.executemany("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, how_voted,"
                      " shares_voted, vote_source, category_type) VALUES (?, ?, ?, '05/27/2025', 'Elect Nominee A',"
                      " 'FOR', 9, 'ISSUER', 'DIRECTOR ELECTIONS')",
                      [(acc, f"Co {k}", f"{k:06d}AA1") for k in range(30)])
    c.commit()
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {"m": {"display_name": "M", "npx_ciks": [
        {"cik": "1", "adviser_key": "OWN"}, {"cik": "2", "adviser_key": "EXTERNAL"}]}})
    eng = engine.Engine(tmp_path / "e.db", tmp_path / "l.db")
    assert story._record(eng, {"institution": "m", "adviser": "OWN", "subject": "directors"}).text
    with pytest.raises(story.StoryError):
        story._record(eng, {"institution": "m", "adviser": "EXTERNAL", "subject": "directors"})


def test_a_package_names_itself_by_the_release_people_cite(conn, tmp_path):
    rel._build(conn, tmp_path)
    out = tmp_path / "rel" / "vt"
    assert '"version": "t"' in (out / "datapackage.json").read_text()
    assert "version t (commit" in (sheet := (out / "DATASHEET.md").read_text())
    assert "aum_usd_tr" not in sheet


def test_state_streets_votes_at_banks_are_not_called_state_streets():
    """The funds' board votes "certain bank" shares by ISS's policy since October 2023; State Street decides the rest."""
    from glasshouse import registry
    inst = registry.load()
    for e in inst["state_street"]["npx_ciks"]:
        rules = engine.normalize_rules(e)
        engine.validate_rules(rules, e["cik"])

        def who(cusip, day, isin="", rules=rules):
            return engine.resolve_key(rules, "S000006408", day, cusip, isin)
        assert who("060505104", "2024-04-24") == "UNRESOLVED"        # Bank of America
        assert who("", "2025-05-02", "GB0005405286") == "UNRESOLVED"  # HSBC, by ISIN
        assert who("060505104", "2023-04-25") == "SSGA"              # before the board kept them
        assert who("037833100", "2024-02-28") == "SSGA"              # Apple
        assert who("060505104", None) == "UNDATED"
        assert engine.rule_keys(rules) == {"SSGA", "UNRESOLVED"}
    rows = [r for r in rel.release.voting_advisers_rows(inst)[0] if r[0] == "state_street"]
    named = [dict(zip(rel.release.VOTING_ADVISERS_COLS, r, strict=True)) for r in rows]
    assert {(r["adviser_key"], bool(r["issuers"])) for r in named} == {("SSGA", False), ("UNRESOLVED", True)}


def test_two_northern_funds_vote_by_another_policy():
    from glasshouse import registry
    e = registry.load()["northern_trust"]["npx_ciks"][0]
    keys = {s: engine.resolve_key(engine.normalize_rules(e), s, "2024-05-01") for s in ("S000019579", "S000055816", "S000000001")}
    assert keys == {"S000019579": "NTI_SRI", "S000055816": "NTI_SRI", "S000000001": "NTI"}


def test_the_votes_file_and_the_index_agree_on_a_rule_for_one_company(conn, tmp_path):
    """Two companies, one fund: only the votes at the bank lose the manager's key."""
    reg = {"alpha": {"npx_ciks": [{"cik": "1", "adviser_key": "ALPHA", "adviser_source": "https://www.sec.gov/x",
                                   "issuer_adviser": [{"key": "UNRESOLVED", "from": "2023-07-01", "issuers": ["060505"]}]}]}}
    ids = [r[0] for r in conn.execute("SELECT id FROM institutions")]
    assert ids, "the shared world has managers"
    iid = conn.execute("SELECT institution_id FROM filings WHERE cik IS NOT NULL LIMIT 1").fetchone()[0]
    cik = conn.execute("SELECT cik FROM filings WHERE institution_id=? LIMIT 1", (iid,)).fetchone()[0]
    reg = {iid: {"npx_ciks": [dict(reg["alpha"]["npx_ciks"][0], cik=cik)]}}
    acc = conn.execute("SELECT accession FROM filings WHERE institution_id=? LIMIT 1", (iid,)).fetchone()[0]
    for cusip, name in (("060505104", "BANK OF AMERICA CORP"), ("037833100", "APPLE INC")):
        conn.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, category_type, "
                     "vote_source, how_voted, shares_voted, vote_series, is_duplicate) VALUES "
                     "(?,?,?,'04/24/2024','Report on Lobbying','OTHER','SECURITY HOLDER','FOR',10,'S000000009',0)",
                     (acc, name, cusip))
    conn.commit()
    engine.build(tmp_path / "l.db", tmp_path / "e.db", reg)
    eng = engine.sqlite3.connect(tmp_path / "e.db")
    index = dict(eng.execute("SELECT cusip, adviser FROM proposals WHERE institution_id=? AND description LIKE "
                             "'Report on Lobbying%' AND cusip IN ('060505104','037833100')", (iid,)).fetchall())
    assert index == {"060505104": "UNRESOLVED", "037833100": "ALPHA"}
    rules, split, shared = rel.release.adviser_context(conn, reg)
    lines = rel.release.votes_rows(conn, ["cusip", "isin", "vote_series"], "WHERE v.vote_series='S000000009'", rules, split, shared)
    assert {r[0]: r[-1] for r in lines()} == index


def test_bny_funds_are_voted_by_newton_or_an_outside_firm():
    """136 AGAINST of Fayez Sarofim & Co. stood under BNY Mellon's name (review of 2026-12-30)."""
    from glasshouse import registry
    rules = {e["cik"].lstrip("0"): engine.normalize_rules(e) for e in registry.load()["bny_mellon"]["npx_ciks"]}
    for r in rules.values():
        engine.validate_rules(r, "bny")

    def who(cik, series, cusip="037833100"):
        return engine.resolve_key(rules[cik], series, "2025-05-01", cusip)
    assert who("318478", "S000000008") == "EXTERNAL"
    assert {who("914775", f"S0000{n}") for n in ("00461", "00462", "00498", "00500", "28808", "31204")} == {"NEWTON"}
    assert who("914775", "S000059726") == "UNRESOLVED"
    assert who("914775", "S000000498", "840441109") == who("318478", "S000000008", "060505104") == "UNRESOLVED"


def test_the_bank_list_holds_foreign_and_renamed_banks():
    from glasshouse import registry
    rules = engine.normalize_rules(registry.load()["state_street"]["npx_ciks"][0])
    for cusip in ("203607106", "840441109", "E19790109", "J4599L102", "J7771X109", "Y7749X101", "42234Q102"):
        assert engine.resolve_key(rules, "S000006408", "2024-06-20", cusip) == "UNRESOLVED", cusip
    assert engine.resolve_key(rules, "S000006408", "2024-06-20", "P1506A107") == "SSGA"     # Santander Chile: voted in 2026


BANK = {"cik": "1", "adviser_key": "ALPHA", "series_adviser": {"S1": [{"key": "EXTERNAL"}]},
        "issuer_adviser": [{"key": "UNRESOLVED", "issuers": ["060505"]}]}


def test_the_company_rule_comes_first_and_reads_the_code_inside_an_isin():
    r = engine.normalize_rules(BANK)
    assert engine.resolve_key(r, "S1", "2024-05-01", "060505104") == "UNRESOLVED"
    assert engine.resolve_key(r, "S1", "2024-05-01", "", "US0605051046") == "UNRESOLVED"
    assert engine.resolve_key(r, "S1", "2024-05-01", "037833100", "US0378331005") == "EXTERNAL"


@pytest.mark.parametrize("issuers, dates", [
    (["60505"], {}), (["BANK OF AMERICA"], {}), (["060505"], {"from": "2024-13-01"}),
    (["060505"], {"from": "2025-01-01", "until": "2024-01-01"})])
def test_a_rule_for_a_company_that_cannot_work_is_refused(issuers, dates):
    bad = dict(BANK, issuer_adviser=[{"key": "UNRESOLVED", "issuers": issuers, **dates}])
    with pytest.raises(ValueError):
        engine.validate_rules(engine.normalize_rules(bad), "x")


def test_one_company_under_two_rules_is_refused():
    bad = dict(BANK, issuer_adviser=[{"key": "A", "issuers": ["060505"]}, {"key": "B", "issuers": ["US0605051046"]}])
    with pytest.raises(ValueError, match="overlap"):
        engine.validate_rules(engine.normalize_rules(bad), "x")
