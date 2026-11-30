"""Pass-through voting-choice funds are UNRESOLVED from the day an SEC filing first
names them as participating (roadmap 6k).

In Vanguard Investor Choice (and its 2023-2025 pilots) shareholders direct their
pro-rata share of each vote to another policy, and the N-PX does not mark which
lines were directed. A single VANGUARD/VPM/VCM key would claim every line was
voted under Vanguard's own policy, so each participating series resolves to the
catch-all UNRESOLVED from its earliest filing date. The evidence (SEC filing per
join date) is cited in config/institutions.yaml.
"""
import pytest

from glasshouse import engine, registry

# (registrant CIK, series id, earliest filing that names the fund, key before)
SAMPLE = [
    # 2023-02-01 497 (0001683863-23-000558), first pilot
    ("52848", "S000063075", "2023-02-01", "VANGUARD"),     # ESG U.S. Stock ETF
    ("891190", "S000030012", "2023-02-01", "VANGUARD"),    # S&P 500 Growth
    ("1021882", "S000030000", "2023-02-01", "VANGUARD"),   # Russell 1000
    # 2023-12-05 497 (0001683863-23-007917)
    ("52848", "S000019698", "2023-12-05", "VANGUARD"),     # Mega Cap
    ("734383", "S000011322", "2023-12-05", "VANGUARD"),    # Dividend Appreciation
    # 2024-11-18 497 (0001683863-24-008346)
    ("1004655", "S000014011", "2024-11-18", "VANGUARD"),   # High Dividend Yield
    ("923202", "S000004384", "2024-11-18", "VANGUARD"),    # Tax-Managed Capital Appreciation
    ("923202", "S000004387", "2024-11-18", "VANGUARD"),    # Tax-Managed Small-Cap
    # 2025-05-29 497 (0001683863-25-004878)
    ("36405", "S000002842", "2025-05-29", "VANGUARD"),     # Growth Index
    ("36405", "S000002840", "2025-05-29", "VANGUARD"),     # Value Index
    ("36405", "S000002843", "2025-05-29", "VANGUARD"),     # Large-Cap Index
    ("36405", "S000002844", "2025-05-29", "VANGUARD"),     # Mid-Cap Index
    # 2025-10-21 497 (0001193125-25-244346)
    ("36405", "S000002839", "2025-10-21", "VANGUARD"),     # 500 Index
    ("36405", "S000002841", "2025-10-21", "VANGUARD"),     # Extended Market
    ("862084", "S000002853", "2025-10-21", "VANGUARD"),    # Institutional Index
]
# 2026-01-14 497 (0001193125-26-012319): the remaining participating funds
JOINED_2026 = [
    ("891190", "S000030013"), ("891190", "S000030014"), ("891190", "S000030015"),
    ("891190", "S000030016"),
    # Small-Cap 600 Index/Growth/Value: Appendix B and the 497 print them as "S&P Mid-Cap 600",
    # a name no Vanguard fund has; the trust's only 600 funds. Unresolving removes a claim only.
    ("891190", "S000030017"), ("891190", "S000030018"), ("891190", "S000030019"),
    ("52848", "S000004448"), ("52848", "S000004441"), ("52848", "S000004451"),
    ("52848", "S000004446"), ("52848", "S000004447"), ("52848", "S000004450"),
    ("52848", "S000004449"), ("52848", "S000004452"), ("52848", "S000004443"),
    ("52848", "S000004445"),
]


def _rules(cik):
    ent = registry.load()["vanguard"]
    e = next(x for x in ent["npx_ciks"] if str(x["cik"]).lstrip("0") == cik)
    return engine.normalize_rules(e)


def _day_before(d):
    from datetime import date, timedelta
    return (date.fromisoformat(d) - timedelta(days=1)).isoformat()


def _day_after(d):
    from datetime import date, timedelta
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


@pytest.mark.parametrize("cik,sid,join,before", SAMPLE)
def test_participating_series_is_unresolved_from_its_join_date(cik, sid, join, before):
    r = _rules(cik)
    assert engine.resolve_key(r, sid, _day_before(join)) == before
    assert engine.resolve_key(r, sid, join) == "UNRESOLVED"
    assert engine.resolve_key(r, sid, _day_after(join)) == "UNRESOLVED"
    assert engine.resolve_key(r, sid, "2026-06-01") == "UNRESOLVED"


@pytest.mark.parametrize("cik,sid", JOINED_2026)
def test_2026_joiners_keep_their_team_key_until_the_join_date(cik, sid):
    r = _rules(cik)
    assert engine.resolve_key(r, sid, "2025-12-01") == "VANGUARD"
    assert engine.resolve_key(r, sid, "2026-01-13") in ("VPM", "VCM")
    assert engine.resolve_key(r, sid, "2026-01-14") == "UNRESOLVED"
    assert engine.resolve_key(r, sid, "2026-09-01") == "UNRESOLVED"


def test_non_participating_series_are_unchanged():
    assert engine.resolve_key(_rules("36405"), "S000002848", "2026-06-01") == "VCM"  # Total Stock Market
    assert engine.resolve_key(_rules("52848"), "S000004440", "2026-06-01") == "VPM"  # FTSE Social
    assert engine.resolve_key(_rules("862084"), "S000002855", "2026-06-01") == "VCM"  # Inst. Total Stock
    assert engine.resolve_key(_rules("1021882"), "S000030002", "2026-06-01") == "VPM"  # Russell 1000 Growth
