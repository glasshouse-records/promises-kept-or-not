"""NY Life / Candriam: the Candriam summary printed in the NYLIM Funds Trust SAI is
extracted from its own sentence to the next sub-adviser heading, bullet glyphs and the
SAI's page numbers do not make an edition, and the wording-only reprints are declared."""
from glasshouse import registry
from glasshouse.contradictions import identity_hash
from glasshouse.ingest.sai_appendix import extract_section

LABEL = "candriam-proxy-voting-policy-as-printed-in-sai-trust"


def _cfg():
    doc = next(d for d in registry.load()["new_york_life"]["commitments"] if d["label"] == LABEL)
    assert doc["adviser_key"] == "CANDRIAM"
    return doc["sai_appendix"]


def _extract(sai):
    cfg = _cfg()
    return extract_section(sai, cfg["start"], cfg["end"],
                           strip_page_numbers=bool(cfg.get("strip_page_numbers")),
                           strip_patterns=cfg.get("strip_patterns"))


BODY = ("is defined by Candriam{q}s Proxy Voting Committee. This Policy is based on four principles: "
        "{b} The equal treatment of shareholders; {b} The accountability of the Board; and{pg} "
        "{b} The transparency of the companies. {b} A post-vote review of our voting decisions "
        "is performed by Candriam{q}s Proxy Voting Committee")


def _sai(bullet="·", quote="'", page="", heading="MainStay CBRE Global Infrastructure Fund and"):
    return ("The Manager has delegated proxy-voting authority to the Funds' Subadvisor, Candriam. "
            f"A summary of their proxy voting policies and procedures is provided below. Candriam{quote}s "
            "proprietary proxy voting policy "
            + BODY.format(q=quote, b=bullet, pg=page) + f" {heading} Real Estate Fund The Manager "
            "has delegated proxy-voting authority to the Funds' Subadvisor, CBRE.")


def test_bullets_page_numbers_and_quote_style_do_not_make_an_edition():
    a = _extract(_sai(bullet="·", quote="'", page=" 110"))
    b = _extract(_sai(bullet="•", quote="’", page=""))
    assert a is not None and b is not None
    assert identity_hash(a * 3) == identity_hash(b * 3)
    assert "110" not in a and "·" not in a and "•" not in b


def test_section_stops_at_every_renamed_cbre_heading():
    for heading in ("MainStay CBRE Global Infrastructure Fund and", "NYLI CBRE Global Infrastructure Fund and",
                    "NYLIM CBRE Global Infrastructure Fund and"):
        sec = _extract(_sai(heading=heading))
        assert sec.endswith("performed by Candriam's Proxy Voting Committee"), heading
        assert "CBRE" not in sec


def test_a_page_number_after_the_last_bullet_is_dropped():
    sec = _extract(_sai(heading="99 NYLIM CBRE Global Infrastructure Fund and"))
    assert sec is not None and not sec.rstrip().endswith("99")


def test_filing_that_does_not_print_the_policy_extracts_nothing():
    assert _extract("Candriam is the Subadvisor. MainStay CBRE Global Infrastructure Fund") is None


def test_wording_only_reprints_are_declared():
    cfg = _cfg()
    rp = {e["accession"]: e for e in cfg["reprints"]}
    assert set(rp) == {"0001741773-23-002580", "0001741773-24-001397", "0001469192-26-000109"}
    for e in rp.values():
        assert e["same_as_previous"] is True and e["reason"] and e["checked"]
