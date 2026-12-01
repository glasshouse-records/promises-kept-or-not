"""A policy document that states its own market scope is set only against votes in that
market (ROADMAP 6(m)). Scope comes from the registry's `markets` + `markets_evidence`;
a proposal's country is the ISIN country, with a stated digit-first-CUSIP fallback for US."""
import json

from glasshouse import engine, ledger, registry

TEXT = ("<html><body><p>The funds will support board diversity proposals. "
        + "".join(f"Filler sentence number {n} is here. " for n in range(8))
        + "</p></body></html>")
EVID = "Proxy voting policy for U.S. portfolio companies"
# (issuer, cusip, isin): US ISIN, CINS with GB ISIN, digit-first without ISIN,
# CINS without ISIN, no CUSIP at all
ROWS = [("USCO", "111111111", "US1111111111"), ("GBCO", "G22222222", "GB2222222222"),
        ("NOISIN CAN", "333333333", None), ("NOISIN CINS", "H44444444", None),
        ("NOCUSIP", "", None)]


def _engine(tmp_path, commitment, name="s"):
    led = tmp_path / f"{name}.db"
    c = ledger.connect(led)
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('pol','Pol')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url,"
              " retrieval_date, period_of_report, report_type) VALUES ('A-1','1','pol','N-PX',"
              "'https://sec.example/1','2026-01-01','06/30/2024','FUND VOTING REPORT')")
    for issuer, cusip, isin in ROWS:
        c.execute("INSERT INTO votes (accession, issuer_name, cusip, isin, meeting_date,"
                  " vote_description, category_type, vote_source, how_voted,"
                  " management_recommendation, shares_voted, is_duplicate) VALUES"
                  " ('A-1',?,?,?,'05/20/2024','Report on Board Diversity',"
                  "'SHAREHOLDER PROPOSAL','SECURITY HOLDER','AGAINST','FOR',100,0)",
                  (issuer, cusip, isin))
    f = tmp_path / f"{name}.html"
    f.write_text(TEXT)
    c.execute("INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, sha256,"
              " content_path, content_type, size_bytes, wayback_timestamp, text_sha256)"
              " VALUES ('pol','policy','https://pol.example/p.html','2026-01-01','s1',?,"
              "'text/html',1,'20240101000000','t1')", (str(f),))
    c.commit()
    c.close()
    out = tmp_path / f"{name}.engine.db"
    engine.build(led, out, institutions={"pol": {"commitments": [{"label": "policy", **commitment}]}})
    return engine.Engine(out, led)


def _sv(eng):
    env = eng.say_vs_do("pol", "diversity")
    return env["result"][0], env["caveats"]


def test_proposals_carry_the_isin_country(tmp_path):
    e = _engine(tmp_path, {})
    got = {r["issuer_name"]: r["isin_country"] for r in
           e.db.execute("SELECT issuer_name, isin_country FROM proposals")}
    assert got == {"USCO": "US", "GBCO": "GB", "NOISIN CAN": None, "NOISIN CINS": None,
                   "NOCUSIP": None}


def test_us_scoped_version_ignores_a_cins_proposal_and_counts_a_us_isin_one(tmp_path):
    e = _engine(tmp_path, {"markets": ["US"], "markets_evidence": EVID})
    row, cav = _sv(e)
    pv = e.db.execute("SELECT markets, markets_evidence FROM policy_versions").fetchone()
    assert json.loads(pv["markets"]) == ["US"] and pv["markets_evidence"] == EVID
    # USCO by ISIN + the digit-first no-ISIN row by the stated fallback; GBCO, CINS, no-CUSIP out
    assert row["did"]["proposals"] == 2
    assert row["out_of_scope"] == 3 and row["unknown_country"] == 3
    assert not any("scope is not recorded" in c for c in cav)


def test_us_scope_does_not_count_the_gb_isin_row(tmp_path):
    e = _engine(tmp_path, {"markets": ["US"], "markets_evidence": EVID})
    ids = {r["issuer_name"] for r in e.db.execute("SELECT issuer_name FROM proposals")}
    assert "GBCO" in ids          # still in the index, only excluded from this pairing
    row, _ = _sv(e)
    assert row["did"]["against"] == 2     # all five vote AGAINST; only USCO + digit-first count


def test_unscoped_version_counts_everything_and_says_so(tmp_path):
    e = _engine(tmp_path, {})
    row, cav = _sv(e)
    assert row["did"]["proposals"] == 5
    assert row["out_of_scope"] == 0
    assert any("market scope is not recorded; votes in all markets are counted" in c
               for c in cav)


def test_cusip_fallback_applies_only_to_a_us_only_scope_and_is_stated(tmp_path):
    us, cav = _sv(_engine(tmp_path, {"markets": ["US"], "markets_evidence": EVID}, "us"))
    assert any("digit-first CUSIP" in c and "Canadian" in c for c in cav)
    gb, cav2 = _sv(_engine(tmp_path, {"markets": ["GB"], "markets_evidence": "UK only"}, "gb"))
    assert gb["did"]["proposals"] == 1            # only the GB-ISIN row; no fallback for GB
    assert not any("digit-first CUSIP" in c for c in cav2)
    both, _ = _sv(_engine(tmp_path, {"markets": ["US", "CA"], "markets_evidence": "x"}, "usca"))
    assert both["did"]["proposals"] == 1          # fallback needs markets == ["US"] exactly


def test_policy_in_force_states_the_scope(tmp_path):
    e = _engine(tmp_path, {"markets": ["US"], "markets_evidence": EVID})
    env = e.policy_in_force("pol", "2025-01-01", doc_label="policy")
    assert any("applies only to" in c and "US" in c for c in env["caveats"])


def test_every_registry_markets_value_has_evidence_and_real_codes():
    n = 0
    for iid, inst in registry.load().items():
        for c in inst.get("commitments") or []:
            if "markets" in c or "markets_evidence" in c:
                n += 1
                where = f"{iid}/{c.get('label')}"
                assert isinstance(c.get("markets"), list) and c["markets"], where
                assert all(m in engine.ISO_3166_ALPHA2 for m in c["markets"]), where
                assert (c.get("markets_evidence") or "").strip(), where
    assert n >= 2      # Vanguard's two U.S. policies
