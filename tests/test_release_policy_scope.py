"""The released tables carry the market scope (ROADMAP 6(o)): policy_versions gains
markets + markets_evidence (empty when unscoped), proposal_decisions gains isin_country."""
from test_engine_policy_scope import EVID, _engine

from glasshouse import release


def _pv(e):
    cols = release.POLICY_VERSIONS_COLS
    return [dict(zip(cols, r, strict=True)) for r in release.policy_versions_rows(e.ledger, e.db)]


def test_scoped_policy_version_ships_markets_and_evidence(tmp_path):
    e = _engine(tmp_path, {"markets": ["US"], "markets_evidence": EVID})
    (row,) = _pv(e)
    assert row["markets"] == "US" and row["markets_evidence"] == EVID


def test_unscoped_policy_version_ships_empty_markets(tmp_path):
    (row,) = _pv(_engine(tmp_path, {}))
    assert row["markets"] == "" and row["markets_evidence"] == ""


def test_multi_market_scope_is_comma_separated_sorted(tmp_path):
    e = _engine(tmp_path, {"markets": ["GB", "US"], "markets_evidence": EVID})
    assert _pv(e)[0]["markets"] == "GB,US"


def test_proposal_decisions_ship_isin_country_like_the_engine(tmp_path):
    e = _engine(tmp_path, {})
    assert "isin_country" in release.PROPOSAL_COLS
    src = [c if c != "adviser_key" else "adviser" for c in release.PROPOSAL_COLS]
    rows = release._engine_rows(e.db, "proposals", src, release.PROPOSAL_COLS,
                                "proposal_id")()
    got = {d["issuer_name"]: d["isin_country"]
           for d in (dict(zip(release.PROPOSAL_COLS, t, strict=True)) for t in rows)}
    assert got["USCO"] == "US" and got["GBCO"] == "GB" and got["NOCUSIP"] is None


def test_new_columns_are_documented():
    doc = release.NEW_TABLES
    assert {"markets", "markets_evidence"} <= set(doc["policy_versions"])
    assert "isin_country" in doc["proposal_decisions"]
