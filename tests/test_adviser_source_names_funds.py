"""Roadmap 6(n): a registrant's adviser_source must be a filing that names the funds the
rule covers (the 2026-11-30 audit found one-fund or unrelated filings cited instead)."""
from glasshouse import registry

# (institution, cik, accession-folder of the trust-wide filing now cited)
FIXED = {
    ("blackrock", "1100663"): "000119312525291438",
    ("morgan_stanley", "1676326"): "000113322825000635",
    ("john_hancock", "1478482"): "000119312526319029",
    ("dimensional", "1816125"): "000181612526000046",
}
OLD = {
    ("blackrock", "1100663"): "000119312526389481",  # one-fund iShares Future AI Beneficiaries SAI
    ("morgan_stanley", "1676326"): "000113322823005649",  # Parametric ETF SAI
    ("john_hancock", "1478482"): "000113322821001611",  # 2021 Corporate Bond ETF filing
    ("dimensional", "1816125"): "000181612526000095",  # one-fund SAI
}


def _rule(inst, cik):
    for r in registry.load()[inst]["npx_ciks"]:
        if str(r["cik"]) == cik:
            return r
    raise AssertionError((inst, cik))


def test_sources_are_no_longer_the_old_filings_and_are_sec_archives():
    for key, new in FIXED.items():
        r = _rule(*key)
        src = r["adviser_source"]
        assert src.startswith("https://www.sec.gov/Archives/edgar/data/"), key
        assert OLD[key] not in src, key
        assert f"/{new}/" in src, key
        assert r["adviser_verified"] == "2026-12-01", key
