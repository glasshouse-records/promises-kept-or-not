"""NY Life ETF Trust SAI: the Advisor's proxy summary printed inline (2024-26) is
extracted without the following 'Trust is required to disclose' paragraph and the
control-person tables; and the Janus 2026-11-24 reprint is declared."""
from glasshouse import registry
from glasshouse.ingest.sai_appendix import extract_section

LABEL = "nylim-proxy-voting-policy-as-printed-in-sai-etf-trust"
POLICY = ("It is the Advisor’s policy that all proxies shall be voted in the best interest of "
          "clients. The Advisor weighs the cost of voting against the benefit of voting the proxies "
          "to determine whether or not to vote.")


def _cfg(inst, label):
    doc = next(d for d in registry.load()[inst]["commitments"] if d["label"] == label)
    return doc["sai_appendix"]


def test_etf_trust_label_stops_before_the_next_paragraph_and_drops_the_page_number():
    cfg = _cfg("new_york_life", LABEL)
    assert cfg["cik"] == "0001415995"
    sai = ("PROXY VOTING POLICIES It is the policy of the Funds that proxies are voted in the "
           "best interest. A summary of the Advisor’s proxy voting policies and procedures are as "
           "follows: " + POLICY + " 35 The Trust is required to disclose annually the Funds’ "
           "complete proxy voting record. CONTROL PERSONS AND PRINCIPAL HOLDERS OF SECURITIES "
           "A principal holder is any person who owns 5% or more.")
    sec = extract_section(sai, cfg["start"], cfg["end"],
                          strip_page_numbers=bool(cfg.get("strip_page_numbers")),
                          strip_patterns=cfg.get("strip_patterns"))
    assert sec is not None and sec.endswith("to determine whether or not to vote.")
    assert "CONTROL PERSONS" not in sec and "Trust is required" not in sec


def test_2023_sai_without_inline_summary_extracts_nothing():
    cfg = _cfg("new_york_life", LABEL)
    sai = "PROXY VOTING POLICIES a summary of which is included in Appendix A. The Trust is required to disclose annually"
    assert extract_section(sai, cfg["start"], cfg["end"],
                           strip_page_numbers=True) is None


def test_janus_sai_reprint_of_2026_11_24_is_declared():
    cfg = _cfg("janus_henderson", "janus-henderson-proxy-voting-policy-as-printed-in-sai")
    rp = {e["accession"]: e for e in cfg["reprints"]}
    e = rp["0001193125-26-472780"]
    assert e["same_as_previous"] is True and e["reason"] and e["checked"]


def test_ausbil_label_reads_only_the_sai_that_prints_the_policy():
    cfg = _cfg("new_york_life", "ausbil-proxy-voting-policy-as-printed-in-sai-active-etf-trust")
    assert cfg["cik"] == "0001426439"
    printed = ("is listed below: Ausbil Ausbil has adopted Proxy Voting Policies and Procedures. "
               "Ausbil will document all the voting decisions and conflicts of interest. "
               "The Trust is required to disclose annually the Fund’s complete proxy voting record.")
    sec = extract_section(printed, cfg["start"], cfg["end"], strip_page_numbers=True)
    assert sec.endswith("conflicts of interest.") and "Trust is required" not in sec
    # a later SAI that only names Ausbil records nothing
    assert extract_section("Ausbil is the Subadvisor. The Trust is required to disclose annually",
                           cfg["start"], cfg["end"], strip_page_numbers=True) is None
