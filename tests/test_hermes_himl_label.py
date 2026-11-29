"""Federated Hermes / HIML: Hermes Investment Management Limited votes its series under its
own Global Voting Policy and Guidelines, archived under the HERMES_HIML adviser key (its
editions are separate PDFs, so the label lists each address)."""
from glasshouse import registry

LABEL = "hermes-global-voting-policy-and-guidelines"
EDITIONS = {"12-2022", "08-2024", "04-2025", "05-2026"}


def _doc():
    cfg = registry.load()["federated_hermes"]
    return next(d for d in cfg["commitments"] if d["label"] == LABEL)


def test_label_is_keyed_to_himl_not_the_federated_us_advisers():
    doc = _doc()
    assert doc["adviser_key"] == "HERMES_HIML"
    assert doc["adviser_key"] != "FEDERATED_HERMES"
    assert "Hermes Investment Management" in doc["adviser"]


def test_himl_key_is_the_one_the_vote_rows_use():
    cfg = registry.load()["federated_hermes"]
    keys = set()
    for n in cfg["npx_ciks"]:
        for h in n.get("adviser_key_history", []):
            keys.add(h["key"])
        for hist in (n.get("series_adviser") or {}).values():
            keys.update(h["key"] for h in hist)
    assert "HERMES_HIML" in keys


def test_every_declared_edition_address_is_the_publishers_own_host_and_distinct():
    doc = _doc()
    urls = [doc["url"], *doc.get("former_urls", [])]
    assert len(set(urls)) == len(urls)
    for u in urls:
        assert u.startswith("https://www.hermes-investment.com/uploads/") and u.endswith(".pdf")
    stamped = " ".join(urls).lower().replace("_", "-")
    for ed in ("12-2022", "08-2024", "apr25"):
        assert ed in stamped


def test_what_was_not_obtainable_is_documented():
    notes = registry.load()["federated_hermes"]["notes"]
    assert "05-2026" in notes and "Wayback" in notes
