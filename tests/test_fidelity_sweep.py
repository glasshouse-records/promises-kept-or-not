"""Fidelity registrant sweep (docs/research/sweep.md).

Evidence: the SAIs (485BPOS) of each added trust print one proxy-voting policy. Twelve trusts print only the Fidelity
Proxy Voting Guidelines (FMR and its affiliates FMR UK / H.K. / Japan; "Geode" appears only in the board boilerplate), so
they are listed WITHOUT an adviser key (Fidelity has no key; unlabelled = not on record, never guessed), exactly like the
existing FMR-only registrants. Fidelity Commonwealth Trust's only series, the Fidelity Nasdaq Composite Index ETF
(S000006011), prints Geode's voting policy alone in every SAI from 2022-01-25 on, so it is keyed GEODE from that date.
Left out: Covington Trust (mixed Geode index ETFs / FMR active ETFs, needs a per-series pass), Central Investment
Portfolios LLC (no SAI to read), Oxford Street Trust (Geode-advised, N-PX is a notice report with no votes).
"""
from pathlib import Path

import yaml

from glasshouse import engine

CFG = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "institutions.yaml").read_text())
F = CFG["institutions"]["fidelity"]
UNKEYED = {"24238", "754510", "744822", "707823", "320351", "35348", "61397", "35341", "275309", "356494",
           "315700", "720318"}
GEODE_SERIES = {"205323": "S000006011"}
LEFT_OUT = {"1303459", "28540"}
# Fidelity Covington Trust (945908), per-series pass: each ETF group's own SAI prints ONE voter's policy. Series whose SAI
# prints only Geode's Voting Policies are keyed GEODE; FMR-voted series (Fidelity guidelines) have no key, and the
# MSCI sector index ETFs (SAI prints the BlackRock sub-adviser policy) are unresolved: unlabelled, never guessed.
COVINGTON_GEODE = {
    "S000054749", "S000054750", "S000054751", "S000054752", "S000054753", "S000054754", "S000059462", "S000059463",
    "S000064786", "S000064787", "S000064788", "S000066804", "S000068350", "S000073597", "S000073598", "S000073599",
    "S000073600", "S000075902", "S000075903", "S000102554"}
COVINGTON_FMR = {
    "S000062078", "S000068173", "S000068174", "S000068175", "S000070233", "S000070234", "S000070235", "S000070236",
    "S000072125", "S000075296", "S000079685", "S000079686", "S000079687", "S000079688", "S000079689", "S000079690",
    "S000081802", "S000081803", "S000081804", "S000081805", "S000081806", "S000081807", "S000084016", "S000087779",
    "S000087780", "S000087781", "S000087782", "S000087783", "S000099376", "S000102550", "S000102551", "S000102552",
    "S000102553"}
COVINGTON_BLACKROCK_SUB = {"S000042570", "S000042571", "S000042572", "S000042573", "S000042574", "S000042575",
                           "S000042576", "S000042577", "S000042578", "S000042579", "S000047984"}


def _entry(cik):
    return next(e for e in F["npx_ciks"] if str(e["cik"]) == cik)


def _key(cik, series, day):
    return engine.resolve_key(engine.normalize_rules(_entry(cik)), series, day)


def test_added_registrants_present_with_evidence_and_left_out_absent():
    ciks = {str(e["cik"]) for e in F["npx_ciks"]}
    assert (UNKEYED | set(GEODE_SERIES)) <= ciks
    assert not ciks & LEFT_OUT
    assert "945908" in ciks
    for c in UNKEYED | set(GEODE_SERIES):
        e = _entry(c)
        assert e["adviser_source"].startswith("https://www.sec.gov/Archives/"), c
        assert e["name"] and e["adviser_verified"] and e["validated"] and e["adviser"], c
        engine.validate_rules(engine.normalize_rules(e), c)


def test_fmr_only_trusts_are_unlabelled_before_and_after():
    for c in UNKEYED:
        assert not _entry(c).get("adviser_key"), c
        assert not _entry(c).get("series_adviser"), c
        for day in ("2021-06-30", "2025-07-01", "2026-06-30"):
            assert _key(c, "S000000001", day) is None, (c, day)


def test_commonwealth_nasdaq_etf_is_geode_from_the_first_sai_read():
    sid = GEODE_SERIES["205323"]
    assert _key("205323", sid, "2022-06-30") == "GEODE"
    assert _key("205323", sid, "2026-06-30") == "GEODE"
    assert _key("205323", sid, "2022-01-24") is None      # before the evidence
    assert _key("205323", "S000000001", "2026-06-30") is None   # any other series: not on record
    assert not _entry("205323").get("adviser_key")


def test_left_out_registrants_are_documented():
    text = " ".join(str(n) for n in F["voting_scope_notes"])
    for c in LEFT_OUT:
        assert c in text, c


def test_covington_is_keyed_per_series_never_institution_wide():
    e = _entry("945908")
    assert not e.get("adviser_key") and not e.get("adviser_key_history")
    assert e["adviser_source"].startswith("https://www.sec.gov/Archives/edgar/data/945908/")
    assert e["name"] and e["adviser_verified"] and e["validated"]
    rules = engine.normalize_rules(e)
    engine.validate_rules(rules, "945908")
    assert set(rules["series"]) == COVINGTON_GEODE
    assert all(r[0] == "GEODE" for lst in rules["series"].values() for r in lst)


def test_covington_geode_series_geode_only_in_window_and_others_unlabelled():
    for sid in COVINGTON_GEODE:
        assert _key("945908", sid, "2026-07-15") == "GEODE", sid
        assert _key("945908", sid, "2024-03-01") is None, sid     # before the evidence window
    assert _key("945908", "S000102554", "2026-06-21") is None     # the 2026 launch: keyed only from its first SAI
    for sid in COVINGTON_FMR | COVINGTON_BLACKROCK_SUB:
        assert _key("945908", sid, "2026-03-01") is None, sid     # FMR/BlackRock-voted: no Geode label
    assert _key("945908", "S000999999", "2026-03-01") is None     # unknown series: not on record


def test_covington_geode_policy_is_a_published_geode_document():
    docs = {d["label"]: d for d in F["commitments"]}
    assert docs["geode-proxy-voting-policy"]["adviser_key"] == "GEODE"
