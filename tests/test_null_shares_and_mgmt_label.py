"""NULL shares_voted (legacy N-PX) must never crash or print 0; the
management_recommendation column means 'vote WITH/AGAINST management'."""


from glasshouse import fmt


def test_fmt_helpers():
    assert fmt.shares_phrase(None) == "shares not filed"
    assert fmt.shares_phrase(1234.0) == "1,234 shares"
    assert fmt.shares_phrase(0) == "0 shares"          # a filed zero stays a zero
    assert fmt.vote_vs_mgmt("FOR") == "with management"
    assert fmt.vote_vs_mgmt("against") == "against management"
    assert fmt.vote_vs_mgmt("MIXED") == "MIXED"
    assert fmt.vote_vs_mgmt(None) == "—"


# ── other renderers: a NULL count is "shares not filed", never 0, never a crash ──

_EX = {"issuer_name": "ACME", "meeting_date": "05/01/2025", "vote_description": "climate report",
       "how_voted": "AGAINST", "shares_voted": None, "accession": "A-1", "source_url": ""}
