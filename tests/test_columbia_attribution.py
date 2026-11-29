"""Columbia trusts: Columbia Management Investment Advisers (CMIA) votes every series.

Evidence (accessions in config/institutions.yaml): each trust's SAI says "The Funds have
delegated to the Investment Manager the responsibility to vote proxies ..., including Funds
managed by subadvisers", the Investment Manager being CMIA. So each trust carries a
registrant-level, DATED rule (from the earliest SAI read), never an open default. One series,
Columbia Pyrford International Stock Fund, is carved out until the first SAI that no longer
says the Corporate Governance Guidelines "do not apply to Pyrford".
"""
from pathlib import Path

import yaml

from glasshouse import engine

CFG = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "institutions.yaml").read_text())
COL = CFG["institutions"]["columbia"]
# Extended back 2026-11-29 from SAIs of 2020-2021 that say the same sentence with CMIA as the Investment Manager:
# 773757 and 1097519 SAI dated 2020-08-01 (0001193125-20-200926, -20-200652), 1450501 2020-08-01 (-20-200832),
# 1352280 and 1551950 2021-03-01 (-21-056035, -21-056064). Columbia Acorn Trust (2110) is NOT extended: its 2021 and
# 2022 SAIs (0001193125-21-136063, -22-126760) name Columbia Wanger Asset Management as the Investment Manager.
TRUSTS = {"773757": "2020-08-01", "1352280": "2021-03-01", "1097519": "2020-08-01",
          "2110": "2023-05-01", "1551950": "2021-03-01", "1450501": "2020-08-01"}
PYRFORD = "S000074123"
# Added 2026-11-18 (second pass): CIK -> first date CMIA is keyed (each from the SAI / N-CSR read).
# 815425 Variable Insurance Trust: SAI dated 2023-05-01 (0001193125-23-117412), Investment Manager = CMIA.
# 929521 Variable Series Trust (was Wanger Advisors Trust): Investment Manager was Columbia Wanger Asset
# Management (CWAM) until 2025-07-07, so CMIA only from the SAI dated 2026-05-01 (0001193125-26-179394).
# 99614 Tri-Continental, 1471420 Seligman Premium Technology: closed-end, N-CSR Item 7 filed 2023-03-03.
# 1413032 Variable Series Trust II (sweep 2026-11-21): combined SAI dated 2022-05-01 (0001193125-22-125641).
# 2026-11-29: 815425 and 1413032 SAIs dated 2021-05-01 (0001193125-21-135939, -21-135923); closed-end funds N-CSR
# filed 2021-03-02 (0001683863-21-001247, -21-001246); 929521 from 2025-07-07, the Novation of Management Agreement
# effective date in the SAI supplement dated 2025-07-02 (0001193125-25-154509) that replaces CWAM with CMIA as the
# Investment Manager throughout the SAI (dated 2025-05-01, 0001193125-25-095486, delegation sentence unchanged).
MORE = {"815425": "2021-05-01", "929521": "2025-07-07", "99614": "2021-03-02", "1471420": "2021-03-02",
        "1413032": "2021-05-01"}
ALL = {**TRUSTS, **MORE}


def _entry(cik):
    return next(e for e in COL["npx_ciks"] if str(e["cik"]) == cik)


def test_exactly_the_ten_registrants_are_registered_and_none_has_an_open_default():
    assert {str(e["cik"]) for e in COL["npx_ciks"]} == set(ALL)
    for e in COL["npx_ciks"]:
        assert not e.get("adviser_key"), "an undated default would label meetings before the SAI evidence"
        assert e["adviser_source"].startswith("https://www.sec.gov/Archives/")


def test_cmia_is_keyed_only_from_the_earliest_sai_read():
    for cik, first in ALL.items():
        rules = engine.normalize_rules(_entry(cik))
        assert engine.resolve_key(rules, "S000000001", first) == "CMIA"
        assert engine.resolve_key(rules, "S000000001", "2026-06-30") == "CMIA"
        if first <= "2024-11-15":
            assert engine.resolve_key(rules, "S000000001", "2024-11-15") == "CMIA"
        before = (__import__("datetime").date.fromisoformat(first)
                  - __import__("datetime").timedelta(days=1)).isoformat()
        assert engine.resolve_key(rules, "S000000001", before) is None


def test_pyrford_series_is_carved_out_until_the_exception_is_dropped():
    rules = engine.normalize_rules(_entry("1352280"))
    assert engine.resolve_key(rules, PYRFORD, "2025-11-15") == "EXTERNAL"
    assert engine.resolve_key(rules, PYRFORD, "2026-04-30") == "EXTERNAL"
    assert engine.resolve_key(rules, PYRFORD, "2026-05-01") == "CMIA"
    assert engine.resolve_key(rules, "S000099999", "2025-11-15") == "CMIA"   # other series unaffected
    for cik in set(ALL) - {"1352280"}:
        assert PYRFORD not in engine.normalize_rules(_entry(cik))["series"]


def test_variable_series_trust_is_not_keyed_while_wanger_was_the_investment_manager():
    rules = engine.normalize_rules(_entry("929521"))
    assert engine.resolve_key(rules, "S000008981", "2025-07-06") is None   # Columbia Wanger Asset Management voted
    assert engine.resolve_key(rules, "S000008981", "2024-11-15") is None
    assert engine.resolve_key(rules, "S000008981", "2025-07-07") == "CMIA"   # supplement 0001193125-25-154509 effective date
    assert engine.resolve_key(rules, "S000008981", "2025-11-15") == "CMIA"
    assert engine.resolve_key(rules, "S000008981", "2026-05-01") == "CMIA"


def test_acorn_trust_stays_unlabelled_before_2023_because_cwam_was_its_investment_manager():
    rules = engine.normalize_rules(_entry("2110"))
    assert engine.resolve_key(rules, "S000000001", "2022-11-15") is None
    assert engine.resolve_key(rules, "S000000001", "2023-05-01") == "CMIA"


def test_new_registrants_cite_an_edgar_filing_and_carry_no_series_overrides():
    for cik in MORE:
        e = _entry(cik)
        assert e["adviser_source"].startswith("https://www.sec.gov/Archives/")
        assert not e.get("series_adviser")


def test_policy_documents_are_keyed_cmia_and_the_sai_copy_is_its_own_label():
    docs = {d["label"]: d for d in COL["commitments"]}
    assert len(docs) == 2
    assert all(d["adviser_key"] == "CMIA" for d in docs.values())
    sai = [d for lab, d in docs.items() if lab.endswith("-as-printed-in-sai")]
    assert len(sai) == 1 and sai[0]["sai_appendix"]["start"] and sai[0]["sai_appendix"]["end"]
    assert sai[0]["sai_appendix"]["strip_patterns"], "page footers carry the SAI date"
    web = [d for lab, d in docs.items() if not lab.endswith("-as-printed-in-sai")]
    assert web[0]["url"].startswith("https://docs.columbiathreadneedle.com/")


def test_scope_notes_say_what_is_not_keyed():
    notes = " ".join(COL["voting_scope_notes"])
    for word in ("Pyrford", "Variable", "Guidelines", "Wanger", "Tri-Continental"):
        assert word in notes
