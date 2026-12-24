"""Screens S3 (peer outlier) and S5 (ESG-labelled funds): leads over the engine."""

from __future__ import annotations

import json
import sqlite3

from test_engine_share_class import FOUR, _env, _v

from glasshouse import engine, ledger, screens


def _ledger(tmp_path, name):
    path = tmp_path / f"{name}.db"
    c = ledger.connect(path)

    def inst(iid, ciks):
        c.execute("INSERT INTO institutions (id, display_name) VALUES (?,?)", (iid, iid.title()))
        for cik in ciks:
            c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url,"
                      " retrieval_date, period_of_report, report_type) VALUES (?,?,?,'N-PX',?,"
                      "'2026-01-01','06/30/2024','FUND VOTING REPORT')",
                      (f"ACC-{cik}", cik, iid, f"https://sec.example/{cik}"))

    def vote(cik, i, how, date="05/20/2024", series=None, fmt=None, desc=None, pnum=None,
             shares=100, cusip=None):
        c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date,"
                  " vote_description, vote_source, how_voted, management_recommendation,"
                  " shares_voted, vote_series, legacy_format, category_type, is_duplicate,"
                  " proposal_number)"
                  " VALUES (?,?,?,?,?,'SECURITY HOLDER',?,'AGAINST',?,?,?,?,0,?)",
                  (f"ACC-{cik}", f"ISSUER {i}", cusip or f"{i:06d}CUS", date,
                   desc or f"Report on Climate Transition Plan {i}", how, shares, series, fmt,
                   "" if fmt else "SHAREHOLDER PROPOSAL", pnum))

    return c, path, inst, vote


def _build(c, path, tmp_path, registry=None):
    c.commit()
    c.close()
    out = tmp_path / (path.stem + "-engine.db")
    engine.build(path, out, institutions=registry or {})
    return engine.Engine(out, path)


def _s3_engine(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s3")
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4"),
                     ("eps", "5")):
        inst(iid, [cik])
    for i in range(40):                       # voted by four managers; alpha is the outlier
        vote("1", i, "AGAINST")
        for cik in ("2", "3", "4"):
            vote(cik, i, "FOR")
    for i in range(40, 50):                   # only alpha and beta voted: not a peer ballot
        vote("1", i, "FOR")
        vote("2", i, "FOR")
    for i in range(20):                       # eps also deviates, but on 20 ballots only
        vote("5", i, "AGAINST")
    return _build(c, path, tmp_path)


def _s3(eng, **kw):
    return screens.s3_peer_outliers(eng, **kw)["candidates"]


def test_s3_flags_outlier_on_same_ballots_only(tmp_path):
    eng = _s3_engine(tmp_path)
    hits = _s3(eng)
    assert [(h["entity"], h["theme"], h["year"]) for h in hits] == [("alpha", "climate", 2024)]
    h = hits[0]
    # the 10 ballots only beta shared with alpha are not counted: 40, not 50
    assert h["n_ballots"] == 40
    assert h["entity_rate"] == 0.0 and h["peer_median"] == 1.0 and h["n_peers"] >= 2
    assert h["gap_pp"] == -100.0
    assert h["score"] == round(100 * 40 ** 0.5, 2)
    assert len(h["example_proposal_ids"]) == 3 and len(h["example_ballot_keys"]) == 3


def test_s3_floor_drops_entity_under_30_ballots(tmp_path):
    eng = _s3_engine(tmp_path)
    assert all(h["entity"] != "eps" for h in _s3(eng))     # 20 ballots, same deviation


def test_s3_matches_engine_peers_tool(tmp_path):
    eng = _s3_engine(tmp_path)
    h = _s3(eng)[0]
    row = eng.peers(theme="climate", year=2024)["result"]["managers"]["alpha"]
    assert row["shared_proposals"] == h["n_ballots"]
    assert row["support_rate"] == h["entity_rate"]
    assert h["reproduce"] == ["glasshouse ask peers theme=climate year=2024 "
                              "min_managers=3 institution=alpha"]


def test_s3_adviser_separation(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s3adv")
    inst("grp", ["11", "22"])
    inst("beta", ["2"])
    inst("gamma", ["3"])
    for i in range(35):
        vote("11", i, "FOR")                  # adviser AAA: with the peers
        vote("22", i, "AGAINST")              # adviser BBB: against them
        vote("2", i, "FOR")
        vote("3", i, "FOR")
    reg = {"grp": {"npx_ciks": [{"cik": "11", "adviser_key": "AAA"},
                                {"cik": "22", "adviser_key": "BBB"}]}}
    eng = _build(c, path, tmp_path, reg)
    hits = _s3(eng)
    assert [h["entity"] for h in hits] == ["grp/BBB"]      # never pooled as `grp`
    assert hits[0]["reproduce"] == ["glasshouse ask peers theme=climate year=2024 "
                                    "min_managers=3 institution=grp adviser=BBB"]


def test_s3_legacy_split(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s3lg")
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3")):
        inst(iid, [cik])
    for i in range(37):
        legacy = i < 12                       # 12 line-weighted ballots, 25 share-weighted
        date, fmt = ("05/20/2023", "proxyedge") if legacy else ("09/20/2023", None)
        vote("1", i, "AGAINST", date, fmt=fmt)
        vote("2", i, "FOR", date, fmt=fmt)
        vote("3", i, "FOR", date, fmt=fmt)
    h = _s3(_build(c, path, tmp_path))[0]
    assert h["n_ballots"] == 37 and h["includes_legacy"] is True
    assert h["n_legacy_ballots"] == 12 and h["n_ballots_ex_legacy"] == 25
    assert h["holds_without_legacy"] is False             # 25 < 30: rests on legacy rows
    assert h["entity_rate_ex_legacy"] == 0.0


def test_s3_no_legacy_flag_when_none(tmp_path):
    h = _s3(_s3_engine(tmp_path))[0]
    assert h["includes_legacy"] is False and h["n_legacy_ballots"] == 0
    assert h["holds_without_legacy"] is True


# ------------------------------------------------------------------------- S5

def test_esg_name_regex_word_boundaries():
    for name in ("ESG Leaders Index", "Acme Sustainable Equity", "Acme Sustainability Fund",
                 "Low-Carbon Target", "Low Carbon Fund", "Paris-Aligned Equity",
                 "Fossil Fuel Free Core", "Clean Energy", "Global Impact Fund",
                 "Responsible Investing", "Social Choice", "Green Bond", "Climate Action",
                 "esg screened"):
        assert screens.esg_name(name), name
    for name in ("Impactful Growth", "Greenwich Core", "Socialite Fund", "Cleanse Fund",
                 "Acme Core Equity", "Parisian Value", "Irresponsible", None, ""):
        assert not screens.esg_name(name), name


def _s5_engine(tmp_path, other_adviser=False):
    c, path, inst, vote = _ledger(tmp_path, "s5")
    inst("hh", ["11", "22"] if other_adviser else ["11"])
    for cik, sid, name in (("11", "S1", "Acme Sustainable Equity"),
                           ("11", "S2", "Acme Core Equity"),
                           ("11", "S3", "Acme Impactful Growth"),
                           ("22", "S4", "Other Core Equity")):
        if cik == "22" and not other_adviser:
            continue
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, f"ACC-{cik}", name))
    for i in range(35):
        vote("11", i, "AGAINST", series="S1")         # the ESG-named fund votes against
        vote("11", i, "FOR", series="S2")
        vote("11", i, "FOR", series="S3")             # "Impactful": not an ESG name
        if other_adviser:
            vote("22", i, "FOR", series="S4")
    reg = ({"hh": {"npx_ciks": [{"cik": "11", "adviser_key": "AAA"},
                                {"cik": "22", "adviser_key": "BBB"}]}}
           if other_adviser else {})
    return _build(c, path, tmp_path, reg)


def _themed(out):
    """S5 rows for one theme (the pooled summary rows left out)."""
    return [c for c in out["candidates"] if c["theme"] != "pooled" and not c.get("by_year")]


def test_s5_flags_esg_named_fund_voting_below_its_siblings(tmp_path):
    out = screens.s5_esg_funds(_s5_engine(tmp_path))
    hits = _themed(out)
    assert len(hits) == 1
    h = hits[0]
    assert (h["series_id"], h["series_name"]) == ("S1", "Acme Sustainable Equity")
    assert h["n_ballots"] == 35 and h["entity_rate"] == 0.0 and h["peer_median"] == 1.0
    assert h["n_peers"] == 2                              # S2 and S3, not S1 itself
    assert h["gap_pp"] == -100.0 and h["score"] == round(100 * 35 ** 0.5, 2)
    assert len(h["example_proposal_ids"]) == 3
    assert h["reproduce"][0] == "glasshouse ask fund_record series_id=S1 theme=climate"
    assert h["reproduce"][1].startswith("glasshouse ask fund_votes proposal_id=")
    assert h["label"] == "with_house" and h["theme"] == "climate"
    assert [m["series_name"] for m in out["matched_funds"]] == ["Acme Sustainable Equity"]


def test_s5_never_compares_with_another_advisers_funds(tmp_path):
    # S4 belongs to adviser BBB: S1 has the same-adviser siblings S2 and S3 only
    hits = _themed(screens.s5_esg_funds(_s5_engine(tmp_path, other_adviser=True)))
    assert len(hits) == 1 and hits[0]["entity"] == "hh/AAA" and hits[0]["n_peers"] == 2


def test_s5_floor_and_both_directions_when_esg_fund_votes_for(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s5b")
    inst("hh", ["11"])
    for sid, name in (("S1", "Acme ESG Fund"), ("S2", "Acme Core")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", name))
    for i in range(29):                                    # 29 shared: under the floor
        vote("11", i, "AGAINST", series="S1")
        vote("11", i, "FOR", series="S2")
    assert screens.s5_esg_funds(_build(c, path, tmp_path))["candidates"] == []   # floor

    c, path, inst, vote = _ledger(tmp_path, "s5c")
    inst("hh", ["11"])
    for sid, name in (("S1", "Acme ESG Fund"), ("S2", "Acme Core")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", name))
    for i in range(35):                                    # ESG fund 20 pp ABOVE siblings
        vote("11", i, "FOR", series="S1")
        vote("11", i, "FOR" if i < 28 else "AGAINST", series="S2")
    rows = _themed(screens.s5_esg_funds(_build(c, path, tmp_path)))
    assert [(r["label"], r["gap_pp"]) for r in rows] == [("differs", 20.0)]   # reported, not hidden


def test_s5_legacy_counts(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s5lg")
    inst("hh", ["11"])
    for sid, name in (("S1", "Acme ESG Fund"), ("S2", "Acme Core")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", name))
    for i in range(36):
        legacy = i < 8
        date, fmt = ("05/20/2023", "proxyedge") if legacy else ("09/20/2023", None)
        vote("11", i, "AGAINST", date, series="S1", fmt=fmt)
        vote("11", i, "FOR", date, series="S2", fmt=fmt)
    h = _themed(screens.s5_esg_funds(_build(c, path, tmp_path)))[0]
    assert h["n_ballots"] == 36 and h["n_legacy_ballots"] == 8 and h["includes_legacy"]
    assert h["n_ballots_ex_legacy"] == 28 and h["holds_without_legacy"] is False


def test_screens_are_read_only_and_json_serialisable(tmp_path):
    eng = _s3_engine(tmp_path)
    before = {p: (tmp_path / p).stat().st_mtime_ns for p in ("s3-engine.db", "s3.db")}
    res = screens.run(eng, "all")
    json.dumps(res)
    assert {p: (tmp_path / p).stat().st_mtime_ns for p in before} == before
    try:
        eng.db.execute("CREATE TABLE x (a)")
    except sqlite3.OperationalError:
        pass
    else:
        raise AssertionError("engine db must be read-only")


def test_s5_bulk_lines_agree_with_fund_votes(tmp_path):
    eng = _s5_engine(tmp_path, other_adviser=True)
    names = screens._series_names(eng)
    pids = [r[0] for r in eng.db.execute("SELECT proposal_id FROM proposals")]
    bulk = screens._bulk_lines(eng, {p: {} for p in pids}, names)
    assert pids
    for pid in pids:
        slow = sorted((x["fund_series"], x["fund_series_name"], x["how_voted"])
                      for x in eng.fund_votes(pid)["result"]["lines"])
        fast = sorted((x["fund_series"], x["fund_series_name"], x["how_voted"])
                      for x in bulk[pid])
        assert fast == slow and fast


# ------------------------------------------------------- fund_record (engine tool)

def test_fund_record_counts_each_theme_and_lists_the_ballots(tmp_path):
    eng = _s5_engine(tmp_path)
    env = eng.fund_record(series_id="S1")
    assert env["tool"] == "fund_record" and env["args"] == {"series_id": "S1"}
    [row] = env["result"]["series"]
    assert (row["series_id"], row["series_name"], row["institution"]) == (
        "S1", "Acme Sustainable Equity", "hh")
    t = row["themes"]["climate"]
    assert (t["for"], t["against"], t["split"], t["other"], t["ballots"]) == (0, 35, 0, 0, 35)
    assert len(t["proposals"]) == 35
    pid = t["proposals"][0]["proposal_id"]
    assert t["proposals"][0]["ballot_key"] == eng.db.execute(
        "SELECT ballot_key FROM proposals WHERE proposal_id=?", (pid,)).fetchone()[0]
    assert {x["how_voted"] for x in eng.fund_votes(pid)["result"]["lines"]
            if x["fund_series"] == "S1"} == {"AGAINST"}
    assert env["caveats"]
    # the same series by name, and narrowed by theme/year
    assert eng.fund_record(fund="sustainable equity")["result"]["series"] == env["result"]["series"]
    assert eng.fund_record(series_id="S1", theme="nature")["result"]["series"][0]["themes"] == {}
    assert eng.fund_record(series_id="S1", year=2023)["result"]["series"][0]["themes"] == {}
    got = eng.fund_record(series_id="S1", since="2024-05-01", until="2024-05-31")
    assert got["result"]["series"][0]["themes"]["climate"]["ballots"] == 35
    json.dumps(env)


def test_fund_record_split_other_and_rollback(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "fr")
    inst("hh", ["11"])
    c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES ('S1','ACC-11','Acme')")
    vote("11", 0, "FOR", series="S1")
    vote("11", 1, "AGAINST", series="S1")
    vote("11", 2, "FOR", series="S1")
    vote("11", 2, "AGAINST", series="S1")               # one series, both ways: SPLIT
    vote("11", 3, "ABSTAIN", series="S1")
    vote("11", 4, "AGAINST", series="S1", desc="Remove climate change targets")   # roll-back
    eng = _build(c, path, tmp_path)
    t = eng.fund_record(series_id="S1")["result"]["series"][0]["themes"]["climate"]
    assert (t["for"], t["against"], t["split"], t["other"], t["ballots"]) == (1, 1, 1, 1, 4)


def test_fund_record_applies_the_five_percent_split_rule(tmp_path):
    """A sliver the other way (loaned shares, a sub-account) is not a split: the minority
    side must carry 5% of the shares, as everywhere else in the engine."""
    c, path, inst, vote = _ledger(tmp_path, "fr5")
    inst("hh", ["11"])
    c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES ('S1','ACC-11','Acme')")
    vote("11", 0, "FOR", series="S1", shares=970)
    vote("11", 0, "AGAINST", series="S1", shares=30)      # 3% against: FOR
    vote("11", 1, "AGAINST", series="S1", shares=960)
    vote("11", 1, "FOR", series="S1", shares=40)          # 4% for: AGAINST
    vote("11", 2, "FOR", series="S1", shares=900)
    vote("11", 2, "AGAINST", series="S1", shares=100)     # 10% against: SPLIT
    vote("11", 3, "FOR", series="S1", shares=None)        # no share counts: lines, 1 v 1
    vote("11", 3, "AGAINST", series="S1", shares=None)
    eng = _build(c, path, tmp_path)
    t = eng.fund_record(series_id="S1")["result"]["series"][0]["themes"]["climate"]
    assert (t["for"], t["against"], t["split"], t["other"]) == (1, 1, 2, 0)
    assert {p["position"] for p in t["proposals"] if "ISSUER 2" in p["company"]} == {"SPLIT"}


def test_fund_record_refuses_vague_or_unknown_requests(tmp_path):
    eng = _s5_engine(tmp_path)
    for kw in ({}, {"series_id": "NOPE"}, {"fund": "no such fund"}, {"series_id": "S1", "theme": "x"}):
        try:
            eng.fund_record(**kw)
        except ValueError:
            continue
        raise AssertionError(f"{kw} should have been refused")


def test_fund_record_is_registered_everywhere_tools_are_listed():
    assert "fund_record" in engine.TOOLS
    import inspect
    assert list(inspect.signature(engine.Engine.fund_record).parameters)[1:] == [
        "series_id", "fund", "theme", "year", "since", "until"]


def _dup_ledger(tmp_path, name="dup"):
    """Each issuer's item sits under TWO proposal ids (legacy printed item numbers 1 and 2,
    same company, meeting and wording)."""
    c, path, inst, vote = _ledger(tmp_path, name)
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme ESG Fund"), ("S2", "Acme Core")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(35):
        for pn in ("1", "2"):
            vote("11", i, "AGAINST", "05/20/2023", series="S1", fmt="proxyedge", pnum=pn)
            vote("11", i, "FOR", "05/20/2023", series="S2", fmt="proxyedge", pnum=pn)
    return c, path


def test_a_proposal_under_two_ids_is_counted_once(tmp_path):
    c, path = _dup_ledger(tmp_path)
    eng = _build(c, path, tmp_path)
    assert eng.db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 70
    t = eng.fund_record(series_id="S1")["result"]["series"][0]["themes"]["climate"]
    assert t["ballots"] == 35 and t["against"] == 35 and len(t["proposals"]) == 35
    assert t["collapsed_duplicates"] == 35
    out = screens.s5_esg_funds(eng)
    [h] = _themed(out)
    assert h["n_ballots"] == 35 and h["n_collapsed_duplicates"] == 35
    assert out["n_collapsed_duplicates"] == 35


def test_s5_per_theme_rows_pooled_summary_labels_and_summary_line(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s5t")
    inst("hh", ["11"])
    for sid, nm in (("E1", "Acme ESG Leaders"), ("E2", "Acme Sustainable Core"),
                    ("E3", "Acme Climate Mid"), ("S2", "Acme Core Equity")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    hr = "Report on Human Rights Impact Assessment"
    for i in range(35):                  # climate: core votes FOR on 20 of 35
        core = "FOR" if i < 20 else "AGAINST"
        vote("11", i, core, series="S2")
        vote("11", i, "FOR", series="E1")                  # +42.9 pp: differs
        vote("11", i, core, series="E2")                   # 0 pp: with_house
        vote("11", i, "FOR" if i < 25 else "AGAINST", series="E3")   # +14.3 pp: between
    for i in range(100, 110):            # ten human-rights ballots: under the per-theme floor
        vote("11", i, "AGAINST", series="S2", desc=hr)
        vote("11", i, "AGAINST", series="E1", desc=hr)
    out = screens.s5_esg_funds(_build(c, path, tmp_path))
    rows = {(r["series_id"], r["theme"]): r for r in out["candidates"]}
    assert rows[("E1", "climate")]["label"] == "differs"
    assert rows[("E2", "climate")]["label"] == "with_house"
    assert rows[("E3", "climate")]["label"] == "between"
    assert ("E1", "human-rights") not in rows                 # 10 ballots: per-row floor
    p = rows[("E1", "pooled")]
    assert p["n_ballots"] == 45 and p["pooled"] is True and rows[("E1", "climate")]["pooled"] is False
    assert out["summary"] == ("3 ESG-named series with ≥30 ballots: 1 with house (±5pp), "
                              "1 differ (+15pp or more), 1 between")
    assert out["summary"] in screens.render({"S5": out | {"n_candidates": 0}})


def test_s5_esg_adviser_group_is_compared_with_the_main_group(tmp_path):
    for n, esg_key in enumerate(("MAIN_SUSTAINABILITY", "ZZ")):   # suffix; all-series-ESG
        c, path, inst, vote = _ledger(tmp_path, f"s5g{n}")
        inst("hh", ["11", "22"])
        for cik, sid, nm in (("11", "S1", "Acme Core Equity"), ("22", "S9", "Acme Sustainable Fund")):
            c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                      (sid, f"ACC-{cik}", nm))
        for i in range(35):
            vote("11", i, "AGAINST", series="S1")
            vote("22", i, "FOR", series="S9")
        reg = {"hh": {"npx_ciks": [{"cik": "11", "adviser_key": "MAIN"},
                                   {"cik": "22", "adviser_key": esg_key}]}}
        out = screens.s5_esg_funds(_build(c, path, tmp_path, reg))
        groups = [r for r in _themed(out) if r["kind"] == "group"]
        assert [(g["entity"], g["compared_with"], g["label"], g["n_ballots"], g["gap_pp"])
                for g in groups] == [(f"hh/{esg_key}", "hh/MAIN", "differs", 35, 100.0)], esg_key


# ------------------------------------------------- 3b c1/c2 fixes: guards on both screens

def _s3_base(tmp_path, name, extra=None, n=40, desc=None, reg=None):
    """alpha FOR, beta/gamma AGAINST on n shared ballots; `extra(inst, vote)` adds more."""
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3")):
        inst(iid, [cik])
    if extra:
        extra(inst, vote, c)
    for i in range(n):
        vote("1", i, "FOR", desc=desc and desc.format(i))
        vote("2", i, "AGAINST", desc=desc and desc.format(i))
        vote("3", i, "AGAINST", desc=desc and desc.format(i))
    return c, path, vote


def test_s3_catch_all_buckets_are_never_peers_or_entities(tmp_path):
    def extra(inst, vote, c):
        inst("grp", ["11", "22", "33"])
        for i in range(40):
            vote("11", i, "FOR")              # grp/UNRESOLVED, grp/EXTERNAL, grp/unlabelled
            vote("22", i, "FOR")              # all vote FOR, like alpha: they would pull the
            vote("33", i, "FOR")              # median up and be flagged themselves
    c, path, vote = _s3_base(tmp_path, "s3ca", extra)
    reg = {"grp": {"npx_ciks": [{"cik": "11", "adviser_key": "UNRESOLVED"},
                                {"cik": "22", "adviser_key": "EXTERNAL"},
                                {"cik": "33", "adviser_key": "REAL"}]}}
    out = screens.s3_peer_outliers(_build(c, path, tmp_path, reg))
    ents = {h["entity"]: h for h in out["candidates"]}
    assert "grp/UNRESOLVED" not in ents and "grp/EXTERNAL" not in ents
    assert ents["alpha"]["n_peers"] == 3 and ents["alpha"]["peer_median"] == 0.0
    assert out["excluded_catch_all"] >= 2 * 40 and out["excluded_catch_all_entities"] >= 2


def _harris(inst, vote, c):
    inst("hm", ["11"])
    inst("nx", ["22", "33"])
    for i in range(40):
        vote("11", i, "AGAINST")
        vote("22", i, "AGAINST")
    vote("33", 0, "AGAINST")                  # nx's second adviser votes too: nx is multi-adviser


def test_s3_one_firm_under_two_institutions_counts_once(tmp_path):
    c, path, vote = _s3_base(tmp_path, "s3fm", _harris)
    reg = {"hm": {"npx_ciks": [{"cik": "11", "adviser_key": "HARRIS_ASSOCIATES"}]},
           "nx": {"npx_ciks": [{"cik": "22", "adviser_key": "HARRIS_ASSOCIATES"},
                               {"cik": "33", "adviser_key": "OTHER"}]}}
    out = screens.s3_peer_outliers(_build(c, path, tmp_path, reg))
    h = [x for x in out["candidates"] if x["entity"] == "alpha"][0]
    assert h["n_peers"] == 3                  # beta, gamma and ONE Harris, not four
    assert out["duplicate_firm_entities_dropped"] == 1


def test_s3_firm_via_adviser_key_history_matches_adviser_key(tmp_path):
    c, path, vote = _s3_base(tmp_path, "s3fh", _harris)
    reg = {"hm": {"npx_ciks": [{"cik": "11", "adviser_key_history":
                                [{"key": "HARRIS_ASSOCIATES", "from": "2020-01-01"}]}]},
           "nx": {"npx_ciks": [{"cik": "22", "adviser_key": "HARRIS_ASSOCIATES"},
                               {"cik": "33", "adviser_key": "OTHER"}]}}
    out = screens.s3_peer_outliers(_build(c, path, tmp_path, reg))
    assert [x for x in out["candidates"] if x["entity"] == "alpha"][0]["n_peers"] == 3


def test_s3_low_match_rate_goes_to_low_match_not_the_ranking(tmp_path):
    def extra(inst, vote, c):
        pass
    c, path, vote = _s3_base(tmp_path, "s3lm")
    for i in range(100, 160):                 # 60 alpha-only items: no shared ballot
        vote("1", i, "FOR")
    out = screens.s3_peer_outliers(_build(c, path, tmp_path))
    assert [h["entity"] for h in out["candidates"]] == ["beta", "gamma"]   # they match fully
    (row,) = out["low_match"]
    assert row["entity"] == "alpha" and row["match_rate"] == 0.4
    assert row["n_matched"] == 40 and row["n_theme_year_proposals"] == 100


def test_s3_match_rate_is_reported_on_candidates(tmp_path):
    c, path, vote = _s3_base(tmp_path, "s3mr")
    for i in range(100, 110):
        vote("1", i, "FOR")                   # 40 of 50: 0.8, above the guard
    out = screens.s3_peer_outliers(_build(c, path, tmp_path))
    h = [x for x in out["candidates"] if x["entity"] == "alpha"][0]
    assert h["match_rate"] == 0.8 and out["low_match"] == []


def test_ambiguous_polarity_constant_matches_the_listed_wordings():
    for d in ("Report on Climate Congruency", "Misalignment of lobbying", "THIRD-PARTY review",
              "retirement plan options climate", "net zero transition risk",
              "climate commitments and their impact",
              "Report on the impact of climate commitments",     # word-order variants
              "Climate risk in the retirement plan", "risk of net zero targets"):
        assert screens.AMBIGUOUS_POLARITY.search(d), d
    assert not screens.AMBIGUOUS_POLARITY.search("Report on Climate Transition Plan")


def test_s3_ambiguous_polarity_excluded_by_default_and_kept_by_flag(tmp_path):
    c, path, vote = _s3_base(tmp_path, "s3am", desc="Report on Climate Congruency {}")
    eng = _build(c, path, tmp_path)
    out = screens.s3_peer_outliers(eng)
    assert out["candidates"] == [] and out["n_ambiguous_excluded"] == 120
    kept = screens.s3_peer_outliers(eng, include_ambiguous=True)
    assert "alpha" in [h["entity"] for h in kept["candidates"]]
    assert kept["n_ambiguous_excluded"] == 0


def test_s5_ambiguous_excluded_by_default_and_kept_by_flag(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s5am")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Sustainable Equity"), ("S2", "Acme Core Equity")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(35):
        vote("11", i, "AGAINST", series="S1", desc=f"Report on Climate Congruency {i}")
        vote("11", i, "FOR", series="S2", desc=f"Report on Climate Congruency {i}")
    eng = _build(c, path, tmp_path)
    out = screens.s5_esg_funds(eng)
    assert out["candidates"] == [] and out["n_ambiguous_excluded"] > 0
    assert len(_themed(screens.s5_esg_funds(eng, include_ambiguous=True))) == 1


def test_s5_catch_all_buckets_are_neither_entities_nor_comparison_groups(tmp_path):
    for n, (esg_key, main_key) in enumerate((("UNRESOLVED", "MAIN"),
                                              ("MAIN_SUSTAINABILITY", "UNRESOLVED"))):
        c, path, inst, vote = _ledger(tmp_path, f"s5ca{n}")
        inst("hh", ["11", "22"])
        for cik, sid, nm in (("11", "S1", "Acme Core Equity"), ("22", "S9", "Acme Sustainable Fund")):
            c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                      (sid, f"ACC-{cik}", nm))
        for i in range(35):
            vote("11", i, "AGAINST", series="S1")
            vote("22", i, "FOR", series="S9")
        keys = (main_key, esg_key) if n == 0 else (main_key, esg_key)
        reg = {"hh": {"npx_ciks": [{"cik": "11", "adviser_key": keys[0]},
                                   {"cik": "22", "adviser_key": keys[1]}]}}
        out = screens.s5_esg_funds(_build(c, path, tmp_path, reg))
        assert out["candidates"] == [], (n, out["candidates"])
        assert out["excluded_catch_all"] > 0


def test_s5_a_series_item_is_never_counted_under_two_keys(tmp_path):
    """The same series filed the same items under two adviser keys (a pre-split key and
    its ESG group): each item counts once, under the ESG group."""
    c, path, inst, vote = _ledger(tmp_path, "s5two")
    inst("hh", ["11", "22"])
    for sid, nm, cik in (("S1", "Acme Sustainable Equity", "11"), ("S2", "Acme Core Equity", "11"),
                         ("S5", "Other Core Equity", "22")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, f"ACC-{cik}", nm))
    for i in range(35):
        vote("11", i, "AGAINST", series="S1")
        vote("22", i, "AGAINST", series="S1")
        vote("11", i, "FOR", series="S2")
        vote("22", i, "FOR", series="S5")
    reg = {"hh": {"npx_ciks": [{"cik": "11", "adviser_key": "AAA"},
                               {"cik": "22", "adviser_key": "BBB_ESG"}]}}
    out = screens.s5_esg_funds(_build(c, path, tmp_path, reg))
    rows = [r for r in _themed(out) if r["kind"] == "series" and r["series_id"] == "S1"]
    assert [(r["entity"], r["n_ballots"]) for r in rows] == [("hh/BBB_ESG", 35)]
    assert out["n_collapsed_duplicates"] >= 35


def test_s5_rows_are_split_per_year_as_well_as_pooled(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s5yr")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Sustainable Equity"), ("S2", "Acme Core Equity")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(70):
        date = "05/20/2023" if i < 35 else "05/20/2024"
        vote("11", i, "AGAINST" if i < 35 else "FOR", series="S1", date=date)   # changes in 2024
        vote("11", i, "FOR", series="S2", date=date)
    out = screens.s5_esg_funds(_build(c, path, tmp_path))
    rows = [r for r in out["candidates"] if r["kind"] == "series" and r["theme"] == "climate"]
    pooled_years = [r for r in rows if not r.get("by_year")]
    per_year = {r["year"]: r for r in rows if r.get("by_year")}
    assert [(r["year"], r["n_ballots"]) for r in pooled_years] == [("2023,2024", 70)]
    assert {y: (r["n_ballots"], r["entity_rate"]) for y, r in per_year.items()} == {
        "2023": (35, 0.0), "2024": (35, 1.0)}
    assert per_year["2023"]["reproduce"][0].endswith("series_id=S1 theme=climate year=2023")
    assert out["summary"].startswith("1 ESG-named series")      # per-year rows are not extra series


def _share_class_engine(tmp_path):
    """One issuer, one meeting, one wording, two CUSIPs (common, preferred); S1 voted the
    common only, S2 the preferred only."""
    c, path, inst, vote = _ledger(tmp_path, "cls")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Climate Fund"), ("S2", "Acme Pref Fund")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for sid, cusip, how in (("S1", "000000001", "FOR"), ("S2", "000000002", "AGAINST")):
        c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date,"
                  " vote_description, vote_source, how_voted, management_recommendation,"
                  " shares_voted, vote_series, category_type, is_duplicate)"
                  " VALUES ('ACC-11','ACME CORP',?,'05/20/2024','Report on Climate Transition Plan',"
                  "'SECURITY HOLDER',?,'AGAINST',100,?,'SHAREHOLDER PROPOSAL',0)",
                  (cusip, how, sid))
    return _build(c, path, tmp_path)


def test_a_fund_line_is_never_attached_to_another_share_class_of_the_issuer(tmp_path):
    eng = _share_class_engine(tmp_path)
    rows = eng.db.execute("SELECT proposal_id, cusip FROM proposals").fetchall()
    assert len(rows) == 2
    want = {"000000001": {"S1"}, "000000002": {"S2"}}
    built = eng.bulk_fund_lines([r[0] for r in rows], {})
    for pid, cusip in rows:
        assert {x["fund_series"] for x in built[pid]} == want[cusip]
        # fund_votes (per-proposal ledger read) must agree with the build
        assert {x["fund_series"] for x in eng.fund_votes(pid)["result"]["lines"]} == want[cusip]


def test_bulk_fund_lines_without_proposal_lines_says_to_rebuild(tmp_path):
    import shutil

    import pytest
    _share_class_engine(tmp_path)
    old = tmp_path / "old-engine.db"
    shutil.copy(tmp_path / "cls-engine.db", old)
    con = sqlite3.connect(old)
    con.execute("DROP TABLE proposal_lines")
    con.commit()
    con.close()
    legacy = engine.Engine(old, tmp_path / "cls.db")
    with pytest.raises(ValueError, match="rebuild the engine"):
        legacy.bulk_fund_lines([1], {})
    with pytest.raises(ValueError, match="rebuild the engine"):
        legacy.fund_record(series_id="S1")


def test_proposal_lines_table_matches_the_ledger_read(tmp_path):
    """The build records which lines make up each proposal; bulk_fund_lines reads them
    instead of rescanning the whole ledger (fund_record took ~90 s). fund_votes reads
    the ledger per proposal and must give the same lines."""
    eng = _s5_engine(tmp_path, other_adviser=True)
    assert eng.db.execute("SELECT COUNT(*) FROM proposal_lines").fetchone()[0] == \
        eng.db.execute("SELECT SUM(n_lines) FROM proposals").fetchone()[0]
    names = screens._series_names(eng)
    pids = {r[0]: {} for r in eng.db.execute("SELECT proposal_id FROM proposals")}
    fast = eng.bulk_fund_lines(pids, names)
    slow = {p: eng.fund_votes(p)["result"]["lines"] for p in pids}

    def norm_(d):
        return {p: sorted((x["fund_series"], x["how_voted"], x["shares"]) for x in v)
                for p, v in d.items() if v}

    assert norm_(fast) == norm_(slow) and fast
    only = eng.bulk_fund_lines(pids, names, series={"S1"})
    assert {x["fund_series"] for v in only.values() for x in v} == {"S1"}


# ------------------------------------------------------------------ S1 / S2 (policy screens)

FILLER = " ".join(f"Filler sentence number {k} is here." for k in range(8))
SUPPORT = "We generally support shareholder proposals on climate transition plans."
OPPOSE = "We generally vote against shareholder proposals on climate transition plans."
PATHWAY = "We expect boards to disclose climate transition plans aligned with a 1.5 degree pathway."
CASE = "We review governance matters on their merits."


def _policy(c, tmp_path, iid, label, wb, body):
    f = tmp_path / f"{iid}-{label}-{wb}.html"
    f.write_text(f"<html><body><p>{body} {FILLER}</p></body></html>")
    c.execute("INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, sha256,"
              " content_path, content_type, size_bytes, wayback_timestamp, text_sha256)"
              " VALUES (?,?,'https://x.example/p.html','2026-01-01',?,?,'text/html',1,?,?)",
              (iid, label, f"sha-{iid}-{label}-{wb}", str(f), wb, f"t-{iid}-{label}-{wb}"))


def _s2_engine(tmp_path, name="s2"):
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4"),
                     ("eps", "5")):
        inst(iid, [cik])
    for iid, body in (("alpha", SUPPORT), ("beta", SUPPORT), ("gamma", OPPOSE),
                      ("delta", SUPPORT)):
        _policy(c, tmp_path, iid, "policy", "20230601000000", body)
    _policy(c, tmp_path, "eps", "policy", "20220101000000", SUPPORT)     # a year of no capture
    for i in range(40):
        vote("1", i, "AGAINST")               # hit: says support, votes against
        vote("3", i, "FOR")                   # says oppose: no stance to break
        vote("4", i, "FOR")                   # says support, does
        vote("5", i, "FOR")                   # old capture: over 450 days of archive gap
    for i in range(25):
        vote("2", i, "AGAINST")               # under 30 ballots
    return _build(c, path, tmp_path)


def _s2(eng, **kw):
    return screens.s2_say_vs_do(eng, **kw)["candidates"]


def test_s2_supportive_stance_and_low_rate_is_a_hit_the_rest_are_not(tmp_path):
    eng = _s2_engine(tmp_path)
    out = screens.s2_say_vs_do(eng)
    assert [(h["entity"], h["theme"]) for h in out["candidates"]] == [("alpha", "climate")]
    h = out["candidates"][0]
    vid = eng.policy_versions("alpha")["result"][0]["commitment_id"]
    assert h["version_id"] == vid and h["in_force_from"] == "2023-06-01"
    assert (h["n_ballots"], h["for"], h["against"], h["mixed"]) == (40, 0, 40, 0)
    assert h["entity_rate"] == 0.0 and h["score"] == round(100 * 40 ** 0.5, 2)
    # c4 (a): the same-ballot peer control (gamma, delta, eps voted all 40; beta only 25)
    assert (h["peer_median"], h["n_peers"], h["n_shared"]) == (1.0, 3, 40)
    assert h["gap_pp"] == -100.0
    assert "generally support" in h["said"][0] and "generally support" in h["said_context"][0]
    # the same figures the engine's own tool gives for that version
    did = eng.say_vs_do("alpha", "climate", theme="climate")["result"][0]["did"]
    assert (did["for"], did["against"]) == (h["for"], h["against"])
    assert h["n_ambiguous_ballots"] == 0
    assert out["n_archive_gap_excluded"] >= 1                 # eps: a gapped window is no evidence
    assert len(h["example_proposal_ids"]) == 3
    assert h["reproduce"][0].startswith("glasshouse ask say_vs_do institution=alpha ")


def test_s2_never_pairs_an_advisers_votes_with_another_advisers_policy(tmp_path):
    reg = {"grp": {"npx_ciks": [{"cik": "11", "adviser_key": "AAA"},
                                {"cik": "22", "adviser_key": "BBB"}],
                   "commitments": [{"label": "policy-aaa", "adviser_key": "AAA"},
                                   {"label": "policy-bbb", "adviser_key": "BBB"}]}}
    for name, aaa, bbb in (("s2a", "AGAINST", "FOR"), ("s2b", "FOR", "AGAINST")):
        c, path, inst, vote = _ledger(tmp_path, name)
        inst("grp", ["11", "22"])
        for iid, cik in (("p1", "91"), ("p2", "92"), ("p3", "93")):
            inst(iid, [cik])                       # three peers voting FOR on the same ballots
        _policy(c, tmp_path, "grp", "policy-aaa", "20230601000000", SUPPORT)
        _policy(c, tmp_path, "grp", "policy-bbb", "20230601000000", OPPOSE)
        for i in range(35):
            vote("11", i, aaa)
            vote("22", i, bbb)
            for cik in ("91", "92", "93"):
                vote(cik, i, "FOR")
        hits = _s2(_build(c, path, tmp_path, reg))
        if name == "s2a":       # AAA says support, AAA votes against: hit, on AAA's 35 only
            assert [(h["entity"], h["n_ballots"], h["entity_rate"]) for h in hits] == [
                ("grp/AAA", 35, 0.0)]                          # pooled it would be 0.5
        else:                   # BBB votes against but BBB's policy says oppose
            assert hits == []


def test_s2_legacy_rows_are_flagged_and_counted_apart(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s2lg")
    inst("alpha", ["1"])
    for iid, cik in (("p1", "91"), ("p2", "92"), ("p3", "93")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230101000000", SUPPORT)
    for i in range(40):
        legacy = i < 15
        vote("1", i, "AGAINST", "05/20/2023" if legacy else "09/20/2023",
             fmt="proxyedge" if legacy else None)
        for cik in ("91", "92", "93"):
            vote(cik, i, "FOR", "05/20/2023" if legacy else "09/20/2023",
                 fmt="proxyedge" if legacy else None)
    [h] = _s2(_build(c, path, tmp_path))
    assert h["includes_legacy"] is True and h["n_legacy_ballots"] == 15
    assert h["n_ballots_ex_legacy"] == 25 and h["holds_without_legacy"] is False


def test_s2_catch_all_and_ambiguous_are_excluded_and_counted(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s2ca")
    inst("grp", ["11", "22"])
    for iid, cik in (("p1", "91"), ("p2", "92"), ("p3", "93")):
        inst(iid, [cik])
    _policy(c, tmp_path, "grp", "policy-aaa", "20230601000000", SUPPORT)
    for i in range(35):
        vote("11", i, "AGAINST", desc=f"Report on Climate Congruency {i}")   # ambiguous
        vote("22", i, "AGAINST")                                              # UNRESOLVED
        for cik in ("91", "92", "93"):
            vote(cik, i, "FOR", desc=f"Report on Climate Congruency {i}")
    reg = {"grp": {"npx_ciks": [{"cik": "11", "adviser_key": "AAA"},
                                {"cik": "22", "adviser_key": "UNRESOLVED"}],
                   "commitments": [{"label": "policy-aaa", "adviser_key": "AAA"}]}}
    eng = _build(c, path, tmp_path, reg)
    out = screens.s2_say_vs_do(eng)
    assert out["candidates"] == [] and out["n_ambiguous_excluded"] == 35
    assert [h["n_ballots"] for h in screens.s2_say_vs_do(eng, include_ambiguous=True)["candidates"]] == [35]


def test_s2_stance_filter_rejects_hedged_and_off_theme_sentences():
    ok = screens.stated_support
    assert ok("climate", "We will generally support proposals on climate risk disclosure.")
    assert not ok("climate", "We generally support proposals on board refreshment.")
    assert not ok("climate", "We generally support climate proposals unless they are prescriptive.")
    assert not ok("climate", "We generally vote against climate proposals.")
    assert not ok("climate", "We evaluate climate proposals case-by-case.")


def _s1_engine(tmp_path, name, removed=True, alpha_after="AGAINST", peers_after="FOR",
               n_before=40, n_after=40):
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", PATHWAY + " " + SUPPORT)
    _policy(c, tmp_path, "alpha", "policy", "20240601000000",
            (CASE if removed else PATHWAY) + " " + SUPPORT)
    for i in range(n_before):
        for cik in "1234":
            vote(cik, i, "FOR", "09/20/2023")
    for i in range(100, 100 + n_after):
        vote("1", i, alpha_after, "09/20/2024")
        for cik in "234":
            vote(cik, i, peers_after, "09/20/2024")
    return _build(c, path, tmp_path)


def _s1(eng, **kw):
    return screens.s1_walk_back(eng, **kw)["candidates"]


def test_s1_removed_sentence_and_a_fall_larger_than_peers_is_a_hit(tmp_path):
    eng = _s1_engine(tmp_path, "s1a")
    out = screens.s1_walk_back(eng)
    [h] = out["candidates"]
    vs = {v["captured"]: v["commitment_id"] for v in eng.policy_versions("alpha")["result"]}
    assert (h["entity"], h["theme"]) == ("alpha", "climate")
    assert (h["from_version"], h["to_version"]) == (vs["2023-06-01"], vs["2024-06-01"])
    assert h["from_captured"] == "2023-06-01" and h["to_captured"] == "2024-06-01"
    assert h["removed"] == [PATHWAY] and "climate transition plans" in h["removed_context"][0]
    assert (h["n_before"], h["n_after"]) == (40, 40)
    assert (h["rate_before"], h["rate_after"]) == (1.0, 0.0)
    assert (h["peer_before"], h["peer_after"], h["peer_change_pp"]) == (1.0, 1.0, 0.0)
    assert h["change_pp"] == -100.0 and h["gap_pp"] == -100.0
    assert h["score"] == round(100 * 40 ** 0.5, 2)
    assert h["holds_without_legacy"] is True
    assert any(r.startswith("glasshouse ask policy_diff") for r in h["reproduce"])
    json.dumps(out)


def test_s1_non_hits(tmp_path):
    assert _s1(_s1_engine(tmp_path, "s1n1", removed=False)) == []        # nothing removed
    assert _s1(_s1_engine(tmp_path, "s1n2", peers_after="AGAINST")) == []   # peers fell as far
    assert _s1(_s1_engine(tmp_path, "s1n3", n_after=29)) == []           # 29 after
    assert _s1(_s1_engine(tmp_path, "s1n4", n_before=29)) == []          # 29 before


def test_s1_a_reflowed_sentence_is_not_a_removal(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s1rf")
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", PATHWAY)
    _policy(c, tmp_path, "alpha", "policy", "20240601000000", PATHWAY.replace("We expect", "We expect that"))
    for i in range(40):
        for cik in "123":
            vote(cik, i, "FOR", "09/20/2023")
    for i in range(100, 140):
        vote("1", i, "AGAINST", "09/20/2024")
        vote("2", i, "FOR", "09/20/2024")
        vote("3", i, "FOR", "09/20/2024")
    assert _s1(_build(c, path, tmp_path)) == []


def test_s1_and_s2_are_in_all_and_json_serialisable(tmp_path):
    res = screens.run(_s1_engine(tmp_path, "s1all"), "all")
    assert {"S1", "S2", "S3", "S5"} <= set(res)
    json.dumps(res)
    text = screens.render(res)
    assert "== S1" in text and "== S2" in text


# ------------------------------------------------------------------ c4 fixes

def _s2_peers(tmp_path, name, peer_how, own_desc=None, own=None, policy=SUPPORT, n=40,
              extra=None):
    """alpha says `policy` and votes AGAINST `n` ballots (or per `own`); gamma, delta and eps
    vote `peer_how` on the same ballots."""
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("gamma", "3"), ("delta", "4"), ("eps", "5")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", f"policy-{name}", "20230601000000", policy)
    for i in range(n):
        d = own_desc(i) if own_desc else None
        vote("1", i, own(i) if own else "AGAINST", desc=d)
        for cik in "345":
            vote(cik, i, peer_how, desc=d)
    if extra:
        extra(inst, vote, c)
    return _build(c, path, tmp_path)


def test_s2_a_low_rate_that_peers_share_is_no_hit(tmp_path):
    """c4 (a): Nuveen sat BELOW 40% but ABOVE its peers' median. A rate alone is not a gap."""
    assert _s2(_s2_peers(tmp_path, "s2p1", "AGAINST")) == []        # peers voted the same
    [h] = _s2(_s2_peers(tmp_path, "s2p2", "FOR"))
    assert h["peer_median"] == 1.0 and h["gap_pp"] == -100.0 and h["n_shared"] == 40
    assert h["score"] == round(100 * 40 ** 0.5, 2)                  # gap to peers x sqrt(n)


def test_s2_gap_to_peers_must_reach_20_points_and_peers_are_per_manager_medians(tmp_path):
    # alpha FOR 12 of 40 (30%); peers FOR on 40% of the same ballots: only 10 points below
    def own(i):
        return "FOR" if i < 12 else "AGAINST"
    c, path, inst, vote = _ledger(tmp_path, "s2gap")
    for iid, cik in (("alpha", "1"), ("gamma", "3"), ("delta", "4"), ("eps", "5")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", SUPPORT)
    for i in range(40):
        vote("1", i, own(i))
        for cik in "345":
            vote(cik, i, "FOR" if i < 16 else "AGAINST")
    assert _s2(_build(c, path, tmp_path)) == []


def test_s2_ballots_voted_by_fewer_than_three_managers_are_no_peer_ballots(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s2two")
    for iid, cik in (("alpha", "1"), ("gamma", "3")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", SUPPORT)
    for i in range(40):
        vote("1", i, "AGAINST")
        vote("3", i, "FOR")
    assert _s2(_build(c, path, tmp_path)) == []                     # no peer control possible


def test_proposal_type_classes():
    pt = screens.proposal_type
    assert pt("Report on Climate Lobbying") == "disclosure"
    assert pt("Disclose Scope 3 Emissions") == "disclosure"
    assert pt("Adopt Science-Based Emissions Reduction Targets") == "target"
    assert pt("Set a Net Zero Emissions Goal") == "target"
    assert pt("Report on Climate Transition Plan") == "plan"
    assert pt("Adopt a Transition Plan Aligned with Paris") == "plan"
    assert pt("Elect Directors") == "other"
    assert screens.stance_is_disclosure(
        "We will generally support reasonable shareholder resolutions seeking disclosure of "
        "greenhouse gas emissions and strategies to reduce impact on the global climate.")
    assert not screens.stance_is_disclosure(SUPPORT)


DISCLOSE = "We generally support shareholder proposals seeking disclosure of climate risk."


def test_s2_disclosure_stance_is_measured_on_disclosure_proposals_only(tmp_path):
    """c4 (c): the sentence promises support for disclosure; target/plan proposals are context."""
    def desc(i):
        return f"Report on Climate Risk Disclosure {i}" if i < 35 else f"Adopt Climate Targets {i}"

    def own(i):
        return "AGAINST" if i < 35 else "FOR"
    eng = _s2_peers(tmp_path, "s2ty", "FOR", own_desc=desc, own=own, policy=DISCLOSE, n=45)
    [h] = _s2(eng)
    assert h["basis"] == "disclosure" and h["n_ballots"] == 35 and h["entity_rate"] == 0.0
    assert h["full_theme_n"] == 45 and round(h["full_theme_rate"], 4) == round(10 / 45, 4)
    assert h["type_mix"] == {"disclosure": 35, "target": 10}
    # a plan-stance sentence keeps the whole theme as its basis
    [h2] = _s2(_s2_peers(tmp_path, "s2ty2", "FOR", own_desc=desc, own=own, n=45))
    assert h2["basis"] == "all" and h2["n_ballots"] == 45


def test_s2_the_30_ballot_floor_applies_to_the_disclosure_subset(tmp_path):
    def desc(i):
        return f"Report on Climate Risk Disclosure {i}" if i < 25 else f"Adopt Climate Targets {i}"
    assert _s2(_s2_peers(tmp_path, "s2fl", "FOR", own_desc=desc, policy=DISCLOSE, n=45)) == []


def test_s2_reports_ambiguous_ballots_so_it_reconciles_with_the_say_vs_do_tool(tmp_path):
    """c4 (e): Nuveen n was 50 in the screen and 57 in say_vs_do: the tool counts the
    ambiguous-polarity retirement-plan climate ballots the screen leaves out. The screen now
    says how many, so the two figures reconcile exactly."""
    def desc(i):
        return f"Report on Climate Risk in Retirement Plan Options {i}" if i >= 40 \
            else f"Report on Climate Transition Plan {i}"
    eng = _s2_peers(tmp_path, "s2am", "FOR", own_desc=desc, n=46)
    [h] = _s2(eng)
    did = eng.say_vs_do("alpha", "climate", theme="climate")["result"][0]["did"]
    assert did["for"] + did["against"] == 46 and h["n_ballots"] == 40
    assert h["n_ambiguous_ballots"] == 6
    assert h["n_ballots"] + h["n_ambiguous_ballots"] == did["for"] + did["against"]
    assert h["entity_rate_with_ambiguous"] == 0.0


def _s1_peers(tmp_path, name, peer_fns):
    """alpha falls from FOR to AGAINST; gamma/delta/beta follow `peer_fns` (before, after) FOR
    counts (of 40 ballots each side)."""
    c, path, inst, vote = _ledger(tmp_path, name)
    ciks = {"alpha": "1", "beta": "2", "gamma": "3", "delta": "4"}
    for iid, cik in ciks.items():
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", PATHWAY + " " + SUPPORT)
    _policy(c, tmp_path, "alpha", "policy", "20240601000000", CASE + " " + SUPPORT)
    for i in range(40):
        vote("1", i, "FOR", "09/20/2023")
        for cik, (b, _a) in zip("234", peer_fns):
            vote(cik, i, "FOR" if i < b else "AGAINST", "09/20/2023")
    for i in range(100, 140):
        vote("1", i, "AGAINST", "09/20/2024")
        for cik, (_b, a) in zip("234", peer_fns):
            vote(cik, i, "FOR" if i - 100 < a else "AGAINST", "09/20/2024")
    return _build(c, path, tmp_path)


def test_s1_peer_change_is_the_median_of_each_peers_own_change(tmp_path):
    """c4 (b): one peer collapsing no longer drags the control (the mean would be -33.3)."""
    out = screens.s1_walk_back(_s1_peers(tmp_path, "s1m", [(40, 40), (40, 40), (40, 0)]))
    [h] = out["candidates"]
    assert h["peer_change_pp"] == 0.0 and h["n_peers"] == 3
    assert h["change_pp"] == -100.0 and h["gap_pp"] == -100.0


def test_s1_a_peer_with_under_10_ballots_a_side_is_not_a_peer(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s1few")
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4")):
        inst(iid, [cik])
    _policy(c, tmp_path, "alpha", "policy", "20230601000000", PATHWAY + " " + SUPPORT)
    _policy(c, tmp_path, "alpha", "policy", "20240601000000", CASE + " " + SUPPORT)
    for i in range(40):
        vote("1", i, "FOR", "09/20/2023")
        vote("2", i, "FOR", "09/20/2023")
        vote("3", i, "FOR", "09/20/2023")
        if i < 9:
            vote("4", i, "FOR", "09/20/2023")        # delta: 9 before
    for i in range(100, 140):
        vote("1", i, "AGAINST", "09/20/2024")
        for cik in "234":
            vote(cik, i, "FOR", "09/20/2024")
    [h] = _s1(_build(c, path, tmp_path))
    assert h["n_peers"] == 2


# ------------------------------------------------------------------------- S4

def _s4_engine(tmp_path, name, captures=("20221201000000", "20240115000000"), extra=None,
               peers_after="FOR", n_before=40, n_after=40):
    """alpha supports in season 2023 (votes 05/2023) and opposes in 2024 (05/2024); beta,
    gamma, delta vote the same ballots. Policy captures bracket the two season midpoints
    (2022-12-31, 2023-12-31) closely enough to leave no archive gap."""
    c, path, inst, vote = _ledger(tmp_path, name)
    for iid, cik in (("alpha", "1"), ("beta", "2"), ("gamma", "3"), ("delta", "4")):
        inst(iid, [cik])
    for k, wb in enumerate((*captures, *(extra or ()))):
        _policy(c, tmp_path, "alpha", "policy", wb, f"{SUPPORT} Version {k} has its own words.")
    for i in range(n_before):
        for cik in "1234":
            vote(cik, i, "FOR", "05/20/2023")
    for i in range(100, 100 + n_after):
        vote("1", i, "AGAINST", "05/20/2024")
        for cik in "234":
            vote(cik, i, peers_after, "05/20/2024")
    return _build(c, path, tmp_path)


def _s4(eng, **kw):
    return screens.s4_unexplained_shift(eng, **kw)["candidates"]


def test_s4_season_is_july_to_june():
    assert screens.season_of("2023-06-30") == 2023 and screens.season_of("2023-07-01") == 2024
    assert screens.season_of("2024-01-15") == 2024
    # real data carries dates like '30/0...': no season, never an exception
    assert screens.season_of("30/0") is None and screens.season_of(None) is None


def test_s4_shift_without_policy_change_is_a_hit(tmp_path):
    eng = _s4_engine(tmp_path, "s4a")
    out = screens.s4_unexplained_shift(eng)
    [h] = out["candidates"]
    assert (h["entity"], h["theme"], h["season_a"], h["season_b"]) == ("alpha", "climate", 2023, 2024)
    assert (h["n_a"], h["n_b"], h["rate_a"], h["rate_b"]) == (40, 40, 1.0, 0.0)
    assert h["change_pp"] == -100.0 and h["peer_median_move_pp"] == 0.0 and h["n_peers"] == 3
    assert h["gap_pp"] == -100.0
    assert h["policy_versions_in_range"] == [] and h["policy_coverage"] == "ok"
    assert h["holds_without_legacy"] is True
    json.dumps(out)
    assert "cause" not in h["note"].lower() or "no cause" in h["note"].lower()


def test_s4_non_hits(tmp_path):
    # a policy version captured between the season midpoints explains nothing, but the shift
    # is no longer "unexplained": not a hit, and counted
    eng = _s4_engine(tmp_path, "s4b", extra=("20230601000000",))
    out = screens.s4_unexplained_shift(eng)
    assert out["candidates"] == [] and out["n_policy_version_in_range"] >= 1
    assert _s4(_s4_engine(tmp_path, "s4c", peers_after="AGAINST")) == []   # peers moved equally
    assert _s4(_s4_engine(tmp_path, "s4d", n_after=29)) == []
    assert _s4(_s4_engine(tmp_path, "s4e", n_before=29)) == []


def test_s4_archive_gap_is_reported_not_called_unexplained(tmp_path):
    eng = _s4_engine(tmp_path, "s4g", captures=("20210101000000", "20240115000000"))
    out = screens.s4_unexplained_shift(eng)
    assert out["candidates"] == []
    [g] = out["archive_gap"]
    assert g["policy_coverage"] == "gap" and g["entity"] == "alpha"


def test_s4_no_policy_at_all_is_a_gap(tmp_path):
    eng = _s4_engine(tmp_path, "s4n", captures=())
    out = screens.s4_unexplained_shift(eng)
    assert out["candidates"] == [] and len(out["archive_gap"]) == 1


# ------------------------------------------------------------------------- S6

def _s6_engine(tmp_path, name, n=35, names=("Acme Growth Fund", "Acme Value Fund"),
               second_class=False, same_series=False):
    c, path, inst, vote = _ledger(tmp_path, name)
    inst("hh", ["11"])
    for sid, nm in (("S1", names[0]), ("S2", names[1])):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(n):
        vote("11", i, "FOR", series="S1")
        if second_class:                  # the same series, a second share class, other way
            vote("11", i, "AGAINST", series="S1", cusip=f"CUSIP{i:04d}X")
        elif same_series:
            vote("11", i, "FOR", series="S1", cusip=f"CUSIP{i:04d}X")
            vote("11", i, "FOR", series="S2")
        else:
            vote("11", i, "AGAINST", series="S2")
    return _build(c, path, tmp_path)


def _s6(eng, **kw):
    return screens.s6_internal_split(eng, **kw)["candidates"]


def test_s6_opposite_votes_across_two_series_is_a_split(tmp_path):
    out = screens.s6_internal_split(_s6_engine(tmp_path, "s6a"))
    [r] = [c for c in out["candidates"] if c["theme"] == "climate"]
    assert r["entity"] == "hh" and r["n_ballots"] == 35 and r["n_split"] == 35
    assert r["split_share"] == 1.0 and r["n_benign_index_vs_active"] == 0
    ex = r["examples"][0]
    assert [s["name"] for s in ex["for"]] == ["Acme Growth Fund"]
    assert [s["name"] for s in ex["against"]] == ["Acme Value Fund"]
    assert len(r["examples"]) == 3 and r["holds_without_legacy"] is True
    json.dumps(out)


def test_s6_one_series_two_share_classes_is_not_a_split(tmp_path):
    assert _s6(_s6_engine(tmp_path, "s6b", second_class=True)) == []
    assert _s6(_s6_engine(tmp_path, "s6c", same_series=True)) == []


def test_s6_under_30_ballots_excluded(tmp_path):
    assert _s6(_s6_engine(tmp_path, "s6d", n=29)) == []


def test_s6_index_vs_active_is_benign_and_counted_apart(tmp_path):
    out = screens.s6_internal_split(_s6_engine(
        tmp_path, "s6e", names=("Acme S&P 500 Index Fund", "Acme Value Fund")))
    assert out["candidates"] == [] and out["n_benign_index_vs_active"] == 35
    assert out["n_set_aside"]["fund_type"] == 35
    assert out["benign_examples"][0]["for"][0]["name"] == "Acme S&P 500 Index Fund"


def _s6_multi(tmp_path, name, series, n=35):
    """series: [(name_or_None, 'FOR'|'AGAINST'), ...] one fund series each."""
    c, path, inst, vote = _ledger(tmp_path, name)
    inst("hh", ["11"])
    for i, (nm, _) in enumerate(series):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (f"S{i}", "ACC-11", nm))
    for j in range(n):
        for i, (_, how) in enumerate(series):
            vote("11", j, how, series=f"S{i}")
    return _build(c, path, tmp_path)


def test_s6_esg_index_vs_plain_index_is_set_aside_as_fund_type(tmp_path):
    out = screens.s6_internal_split(_s6_multi(tmp_path, "s6f", [
        ("Acme ESG World Selection Index Fund", "FOR"), ("Acme Stock Index Fund", "AGAINST")]))
    assert out["candidates"] == []
    assert out["n_set_aside"] == {"fund_type": 35, "esg_funds_only": 0}


def test_s6_active_vs_active_is_kept_with_class_mix_and_caveat(tmp_path):
    out = screens.s6_internal_split(_s6_multi(tmp_path, "s6g", [
        ("Acme Growth Fund", "FOR"), ("Acme Value Fund", "AGAINST")]))
    [r] = [c for c in out["candidates"] if c["theme"] == "climate"]
    assert r["class_mix"]["for"] == {"active": 35} and r["class_mix"]["against"] == {"active": 35}
    assert "pass-through" in r["caveat"].lower() and "client-directed" in r["caveat"]
    assert "pass-through" in screens.render({"S6": out | {"n_candidates": 1}}).lower()


def test_s6_esg_active_alone_differs_is_set_aside(tmp_path):
    out = screens.s6_internal_split(_s6_multi(tmp_path, "s6h", [
        ("Acme Sustainable Growth Fund", "FOR"), ("Acme Value Fund", "AGAINST"),
        ("Acme S&P 500 Index Fund", "AGAINST")]))
    assert out["candidates"] == []
    assert out["n_set_aside"] == {"fund_type": 0, "esg_funds_only": 35}


def test_s6_unnamed_series_never_explain_a_split(tmp_path):
    out = screens.s6_internal_split(_s6_multi(tmp_path, "s6i", [
        (None, "FOR"), ("Acme S&P 500 Index Fund", "AGAINST")]))
    [r] = [c for c in out["candidates"] if c["theme"] == "climate"]
    assert r["class_mix"]["for"] == {"unknown": 35}
    assert out["n_set_aside"] == {"fund_type": 0, "esg_funds_only": 0}


def test_s4_s6_are_in_all_and_render(tmp_path):
    res = screens.run(_s4_engine(tmp_path, "s4all"), "all")
    assert {"S4", "S6"} <= set(res)
    json.dumps(res)
    text = screens.render(res)
    assert "== S4" in text and "== S6" in text


# ------------------------------------------------- S6 drivers, policy flag, fund_split

def _pat(tmp_path, name, series, n=35):
    out = screens.s6_internal_split(_s6_multi(tmp_path, name, series, n))
    return [c for c in out["candidates"] if c["theme"] == "climate"][0]


def test_fund_class_etf_alone_is_not_index():
    assert screens.fund_class("NYLI Candriam U.S. Large Cap Equity ETF") == "active"
    assert screens.fund_class("NYLI S&P 500 ETF") == "index"
    assert screens.fund_class("Acme Total Market ETF") == "index"
    assert screens.fund_class("Acme Large Cap Index Fund") == "index"
    assert screens.fund_class("Acme FTSE Developed ETF") == "index"


def test_s6_lone_for_fund_is_an_outlier_driver(tmp_path):
    r = _pat(tmp_path, "s6p1", [("Acme Growth Fund", "FOR"), ("Acme Value Fund", "AGAINST"),
                                ("Acme Core Fund", "AGAINST")])
    assert r["pattern"] == "outlier_fund"
    assert r["driver"]["series_id"] == "S0" and r["driver"]["name"] == "Acme Growth Fund"
    assert r["driver"]["side"] == "FOR" and r["driver"]["lone_share"] == 1.0


def test_s6_team_vs_team_ranks_above_outlier(tmp_path):
    r = _pat(tmp_path, "s6p2", [("A One Fund", "FOR"), ("A Two Fund", "FOR"),
                                ("B One Fund", "AGAINST"), ("B Two Fund", "AGAINST")])
    assert r["pattern"] == "team_split" and r["driver"] is None
    assert screens.S6_PATTERN_RANK["team_split"] < screens.S6_PATTERN_RANK["mixed"] \
        < screens.S6_PATTERN_RANK["outlier_fund"]


def test_s6_mixed_pattern(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s6p3")
    inst("hh", ["11"])
    for i in range(4):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (f"S{i}", "ACC-11", f"Fund {i} Alpha"))
    for j in range(40):                   # a different series is the lone FOR each ballot
        for i in range(4):
            vote("11", j, "FOR" if i == j % 4 else "AGAINST", series=f"S{i}")
    out = screens.s6_internal_split(_build(c, path, tmp_path))
    [m] = [x for x in out["candidates"] if x["theme"] == "climate"]
    assert m["pattern"] == "mixed" and m["driver"] is None


def test_s6_counts_exclude_legacy_by_default(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s6leg")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Growth Fund"), ("S2", "Acme Value Fund")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(35):
        vote("11", i, "FOR", series="S1")
        vote("11", i, "AGAINST", series="S2")
    for i in range(100, 110):
        for sid, how in (("S1", "FOR"), ("S2", "AGAINST")):
            vote("11", i, how, series=sid, fmt="proxyedge", pnum="1")
    out = screens.s6_internal_split(_build(c, path, tmp_path))
    [r] = [x for x in out["candidates"] if x["theme"] == "climate"]
    assert r["n_ballots"] == 35 and r["n_split"] == 35
    assert r["with_legacy_ballots"] == 45 and r["with_legacy_split"] == 45


def test_s6_floor_applies_to_non_legacy_figure(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s6leg2")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Growth Fund"), ("S2", "Acme Value Fund")):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    for i in range(20):
        vote("11", i, "FOR", series="S1")
        vote("11", i, "AGAINST", series="S2")
    for i in range(100, 120):
        for sid, how in (("S1", "FOR"), ("S2", "AGAINST")):
            vote("11", i, how, series=sid, fmt="proxyedge", pnum="1")
    assert _s6(_build(c, path, tmp_path)) == []


DIVERGE = [
    "Portfolio managers may vote differently on the same matter for different funds.",
    "Different portfolio managers may reach different voting decisions.",
    "We are not required to vote consistently across all funds.",
    "The funds may vote the same proxy differently.",
]


def test_divergence_clause_detects_and_rejects():
    for s in DIVERGE:
        assert screens.divergence_clause(s), s
    assert not screens.divergence_clause("We vote all shares in accordance with this policy.")
    assert not screens.divergence_clause("Votes may differ from the board recommendation.")


class _FakePolicy:
    def policy_search(self, query, institution=None, limit=40, adviser=None):
        rows = [
            {"commitment_id": 7, "text": "We vote all shares alike.", "captured": "2023-01-01",
             "url": "u"},
            {"commitment_id": 7, "text": DIVERGE[0], "captured": "2023-01-01", "url": "u"},
            {"commitment_id": 9, "text": DIVERGE[0], "captured": "2025-01-01", "url": "u2"}]
        return {"result": rows}


def test_policy_flag_quotes_latest_sentence_and_version():
    f = screens.policy_divergence(_FakePolicy(), "hh", None)
    assert f["policy_allows_divergence"] is True
    assert f["policy_sentence"] == DIVERGE[0]
    assert f["policy_version_id"] == 9 and f["policy_captured"] == "2025-01-01"

    class Empty:
        def policy_search(self, *a, **k):
            return {"result": []}
    assert screens.policy_divergence(Empty(), "hh", None)["policy_allows_divergence"] is False


def test_fund_split_tool_matches_s6(tmp_path):
    eng = _s6_multi(tmp_path, "s6fs", [("Acme Growth Fund", "FOR"), ("Acme Value Fund", "AGAINST"),
                                       ("Acme Core Fund", "AGAINST")])
    assert "fund_split" in engine.TOOLS and "fund_split" in engine.VOTE_TOOLS
    env = eng.fund_split(institution="hh", theme="climate")
    e = env["result"]["entities"]["hh"]
    assert e["n_ballots"] == 35 and e["n_split"] == 35
    assert e["series"]["S0"]["for"] == 35 and e["series"]["S1"]["against"] == 35
    assert env["caveats"] and env["tool"] == "fund_split"
    [r] = [c for c in screens.s6_internal_split(eng)["candidates"] if c["theme"] == "climate"]
    assert r["n_split"] == e["n_split"] and r["n_ballots"] == e["n_ballots"]


def test_divergence_clause_rejects_vote_differently_from_recommendation():
    assert not screens.divergence_clause(
        "The rationale for a portfolio manager's voting decision is recorded, including "
        "whether the vote has been voted differently from the service provider.")
    assert screens.divergence_clause("Teams may choose to vote differently on a proxy.")


def test_s6_pattern_needs_five_split_ballots(tmp_path):
    r = _pat(tmp_path, "s6few", [("A One Fund", "FOR"), ("A Two Fund", "FOR"),
                                 ("B One Fund", "AGAINST"), ("B Two Fund", "AGAINST")], n=35)
    assert r["pattern"] == "team_split"
    assert screens._s6_pattern([{"for": [{"series_id": "a"}], "against": [{"series_id": "b"},
                                                                         {"series_id": "c"}]}]
                               )[0] == "mixed"


# ------------------------------------------------- repeatable runs: snapshot and diff

def _cand(screen, **kw):
    base = {"screen": screen, "entity": "alpha", "theme": "climate", "year": 2024}
    return base | kw


def _snap(**per_screen):
    return screens.make_snapshot(
        {s: {"candidates": c, "n_candidates": len(c)} for s, c in per_screen.items()},
        built_at="2026-11-28T10:00:00+00:00", commit="abc123")


def test_candidate_key_is_the_natural_key_not_the_position():
    s4 = _cand("S4", season_a=2023, season_b=2024)
    s1 = _cand("S1", from_version=3, to_version=4)
    assert screens.candidate_key(s4) == screens.candidate_key(dict(s4, n_a=99, score=1.0))
    assert screens.candidate_key(s1) != screens.candidate_key(dict(s1, to_version=5))
    s5 = _cand("S5", kind="series", series_id="S000001", by_year=False, pooled=True, year="2024")
    assert screens.candidate_key(s5) != screens.candidate_key(dict(s5, series_id="S000002"))


def test_diff_lists_new_gone_and_changed_and_ignores_rounding_and_order():
    a1, a2 = _cand("S3", n_ballots=40, entity_rate=0.1000), _cand("S3", entity="beta", n_ballots=40,
                                                                  entity_rate=0.2)
    old = _snap(S3=[a1, a2], S6=[])
    # a2 gone; a1 re-ranked with a rounding-level rate wobble: unchanged
    wobble = dict(a1, entity_rate=0.10004)
    new_c = _cand("S3", entity="gamma", n_ballots=31, entity_rate=0.3)
    d = screens.diff_snapshots(old, _snap(S3=[new_c, wobble], S6=[]))
    assert [screens.candidate_key(c) for c in d["S3"]["new"]] == [screens.candidate_key(new_c)]
    assert [c["entity"] for c in d["S3"]["gone"]] == ["beta"]
    assert d["S3"]["changed"] == [] and d["S6"] == {"new": [], "gone": [], "changed": []}
    changed = screens.diff_snapshots(old, _snap(S3=[dict(a1, n_ballots=41), a2], S6=[]))
    [ch] = changed["S3"]["changed"]
    assert ch["entity"] == "alpha" and ch["before"]["n_ballots"] == 40 and ch["after"]["n_ballots"] == 41
    rate = screens.diff_snapshots(old, _snap(S3=[dict(a1, entity_rate=0.15), a2], S6=[]))
    assert len(rate["S3"]["changed"]) == 1
    assert "NEW" in screens.render_diff(d) and "GONE" in screens.render_diff(d)


def test_snapshot_saved_under_the_engine_build_date_with_commit(tmp_path):
    res = {"S3": {"candidates": [_cand("S3", n_ballots=40, entity_rate=0.1)], "n_candidates": 1}}
    snap = screens.make_snapshot(res, built_at="2026-11-28T10:00:00+00:00", commit="abc123")
    p = screens.save_snapshot(snap, tmp_path)
    assert p.name == "2026-11-28.json"
    got = json.loads(p.read_text())
    assert got["engine_built_at"] == "2026-11-28T10:00:00+00:00" and got["git_commit"] == "abc123"
    # a rebuild the same day does not overwrite the earlier snapshot
    snap2 = screens.make_snapshot(res, built_at="2026-11-28T15:30:00+00:00", commit="abc123")
    p2 = screens.save_snapshot(snap2, tmp_path)
    assert p2 != p and p.exists()
    assert screens.list_snapshots(tmp_path) == [p, p2]


def test_engine_built_at_reads_the_build_meta(tmp_path):
    eng = _s6_engine(tmp_path, "bt")
    assert screens.engine_built_at(eng).startswith("20")


# ------------------------------------------------- S6 unnamed series, one firm, cosmetics

def test_s6_unnamed_series_shows_id_and_a_name_from_the_legacy_headings(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s6u")
    inst("hh", ["11"])
    for sid, nm in (("S1", "Acme Growth Fund"), ("S2", None), ("S3", None)):
        c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                  (sid, "ACC-11", nm))
    c.execute("INSERT INTO legacy_parse (accession, document, series_fallback) VALUES (?,?,?)",
              ("ACC-11", "doc", repr([("ACME FRONTIER FUND", "S2", 12), ("ACME ONE", "", 3)])))
    for i in range(35):
        vote("11", i, "FOR", series="S1")
        vote("11", i, "AGAINST", series="S2")
        vote("11", i, "AGAINST", series="S3")
    eng = _build(c, path, tmp_path)
    out = screens.s6_internal_split(eng)
    [r] = [x for x in out["candidates"] if x["theme"] == "climate"]
    ag = {s["series_id"]: s for s in r["examples"][0]["against"]}
    assert ag["S2"]["name"] is None and ag["S2"]["name_fallback"] == "ACME FRONTIER FUND"
    assert ag["S3"]["name"] is None and ag["S3"]["name_fallback"] is None
    text = screens.render({"S6": out | {"n_candidates": len(out["candidates"])}})
    assert "S2 ACME FRONTIER FUND (legacy heading)" in text and "S3 unknown" in text
    json.dumps(out)


def _two_filings_of_one_adviser(tmp_path, name):
    """hm (single adviser key) and nx (two keys) both carry HARRIS_ASSOCIATES."""
    c, path, inst, vote = _ledger(tmp_path, name)
    inst("hm", ["11"])
    inst("nx", ["22", "33"])
    for acc, sids in (("ACC-11", ("A", "B")), ("ACC-22", ("C", "D"))):
        for s in sids:
            c.execute("INSERT INTO fund_series (series_id, accession, name) VALUES (?,?,?)",
                      (s, acc, f"Fund {s}"))
    for i in range(35):
        vote("11", i, "FOR", series="A")
        vote("11", i, "AGAINST", series="B")
        vote("22", i, "FOR", series="C")
        vote("22", i, "AGAINST", series="D")
    vote("33", 0, "FOR")                      # nx is multi-adviser: entity nx/HARRIS_ASSOCIATES
    reg = {"hm": {"npx_ciks": [{"cik": "11", "adviser_key": "HARRIS_ASSOCIATES"}]},
           "nx": {"npx_ciks": [{"cik": "22", "adviser_key": "HARRIS_ASSOCIATES"},
                               {"cik": "33", "adviser_key": "OTHER"}]}}
    return _build(c, path, tmp_path, reg)


def test_s6_one_adviser_under_two_institutions_is_one_entity(tmp_path):
    out = screens.s6_internal_split(_two_filings_of_one_adviser(tmp_path, "s6m"))
    cl = [x for x in out["candidates"] if x["theme"] == "climate"]
    assert len(cl) == 1
    assert cl[0]["institution_ids"] == ["hm", "nx"]
    assert sorted(cl[0]["entities"]) == ["hm", "nx/HARRIS_ASSOCIATES"]


def test_s4_one_adviser_under_two_institutions_is_one_entity_and_not_its_own_peer(tmp_path):
    c, path, inst, vote = _ledger(tmp_path, "s4m")
    for iid, ciks in (("alpha", ["1"]), ("alpha2", ["5", "6"]), ("beta", ["2"]),
                      ("gamma", ["3"]), ("delta", ["4"])):
        inst(iid, ciks)
    for i in range(40):
        for cik in "12345":
            vote(cik, i, "FOR", "05/20/2023")
    for i in range(100, 140):
        for cik in "15":
            vote(cik, i, "AGAINST", "05/20/2024")
        for cik in "234":
            vote(cik, i, "FOR", "05/20/2024")
    vote("6", 0, "FOR", "05/20/2024")
    reg = {"alpha": {"npx_ciks": [{"cik": "1", "adviser_key": "ALPHA_CO"}]},
           "alpha2": {"npx_ciks": [{"cik": "5", "adviser_key": "ALPHA_CO"},
                                   {"cik": "6", "adviser_key": "OTHER"}]}}
    out = screens.s4_unexplained_shift(_build(c, path, tmp_path, reg))
    rows = out["candidates"] + out["archive_gap"]
    cl = [x for x in rows if x["theme"] == "climate"]
    assert len(cl) == 1
    assert cl[0]["institution_ids"] == ["alpha", "alpha2"] and cl[0]["n_peers"] == 3


def test_render_header_omits_the_entity_clause_it_cannot_count(tmp_path):
    res = screens.run(_s4_engine(tmp_path, "hdr"), "all")
    text = screens.render(res)
    assert "of 0 catch-all entities" not in text


def test_s3_share_class_rows_collapsed_counts_a_two_theme_ballot_once(tmp_path):
    votes = []
    for i in range(35):
        d = f"Report on Climate and Human Rights Risk {i}"
        votes += [_v(c, how="AGAINST", desc=d, iid="alpha") for c in FOUR]
        votes += [_v(FOUR[0], how="FOR", desc=d, iid=x) for x in ("beta", "gamma")]
    eng = _env(tmp_path, votes, insts=("alpha", "beta", "gamma", "delta"))
    res = screens.s3_peer_outliers(eng)
    assert res["share_class_rows_collapsed"] == 35 * 3     # not 2 themes x 105


def test_s5_mixed_is_named_for_what_it_counts(tmp_path):
    res = screens.s5_esg_funds(_s6_engine(tmp_path, "s5mx"))
    assert "mixed_series_ballots" in res and "mixed" not in res
    text = screens.render({"S5": res | {"n_candidates": 0}})
    assert "MIXED series-ballots" in text


def test_votes_that_come_in_series_do_not_look_like_many_decisions():
    """Ten firms with the same habits, each casting every decision on three ballots in a row:
    a nominal 1 in 40 must not be more than that (it was 18 in 100)."""
    import random
    import statistics
    rng, hits = random.Random(1), 0

    def rate():
        return sum(3 * (rng.random() < .5) for _ in range(10)) / 30
    for _ in range(2000):
        mine, peers = rate(), statistics.median(rate() for _ in range(10))
        c = {"screen": "S3", "peer_median": peers, "entity_rate": mine, "n_ballots": 30,
             "gap_pp": (mine - peers) * 100}
        hits += abs(c["gap_pp"]) >= 15 and screens.chance(c, 1) <= 1 / 40
    assert hits / 2000 <= 1 / 40


def test_luck_is_named_as_luck():
    """Among 300 firms that all vote by the same coin, screens must not present a discovery;
    a firm that really differs must still stand out."""
    import random
    rng = random.Random(7)

    def row(n, rate):
        mine = sum(rng.random() < rate for _ in range(n)) / n
        return {"screen": "S3", "n_ballots": n, "entity_rate": mine, "peer_median": 0.5,
                "gap_pp": (mine - 0.5) * 100}
    flagged = false_finds = 0
    for _ in range(100):                                         # 100 whole screen runs
        rows = [c for c in (row(rng.choice((30, 60, 120)), 0.5) for _ in range(300))
                if abs(c["gap_pp"]) >= screens.GAP_PP]
        flagged += len(rows)
        false_finds += any(screens.chance(c, 300) <= screens.CHANCE_LIMIT for c in rows)
    assert flagged > 1000                                        # luck alone fills the list
    assert false_finds <= 10                                     # and is told apart
    assert screens.chance({"screen": "S3", "n_ballots": 60, "entity_rate": 0.05,
                           "peer_median": 0.6, "gap_pp": -55.0}, 300) < screens.CHANCE_LIMIT
    small = {"screen": "S4", "n_a": 30, "n_b": 30, "rate_a": 0.6, "rate_b": 0.33, "gap_pp": -27.0}
    assert screens.chance(small, 200) > screens.CHANCE_LIMIT
