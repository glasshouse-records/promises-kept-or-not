"""'Vote Instruction' HTML-table layout (First Trust ETF IV, 0001445546-23-005285): layout
recognition, the row parser on a trimmed excerpt of the real filing, and the closed rules
(contract: docs/research/legacy-npx.md, "Vote Instruction HTML-table layout").
The fixture holds the filing's own markup: a fund banner row + meeting, a fund heading
paragraph + meeting, a meeting of the SEC-caption layout of the same filing (not read), and
a fund with no votes."""
from __future__ import annotations

from pathlib import Path

from glasshouse import ledger
from glasshouse.ingest import legacy_iss
from glasshouse.ingest import legacy_voteinstr as V
from glasshouse.ingest.legacy_issueno import KEYS

FIX = Path(__file__).parent / "fixtures" / "legacy_voteinstr" / "ft4_excerpt.htm"
TEXT = FIX.read_text()


def _tr(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def _hdr():
    return _tr("Proponent", "&nbsp;", "Proposal Text", "&nbsp;", "Vote Instruction", "&nbsp;",
               "Voted", "&nbsp;", "Vote Against Management")


def _meeting(issuer="Acme Corp", tick="ACM", cusip="000000000", date="25-Jan-23", props=()):
    return (_tr(issuer) + _tr(f"Ticker: {tick}") + _tr(f"Primary CUSIP: {cusip}")
            + _tr(f"Meeting Date: {date}") + _hdr() + "".join(props))


def _prop(who="Management", text="Elect Director A", vote="For", voted="Yes", against="No"):
    return _tr(who, "&nbsp;", text, "&nbsp;", vote, "&nbsp;", voted, "&nbsp;", against)


def _doc(*parts, fund="First Trust Demo ETF"):
    return ("<TABLE><TR><TD COLSPAN=9 STYLE=\"border-top: Black 1pt solid\">" + fund + "</TD></TR>" + "".join(parts) + "</TABLE>")


# -- layout recognition ------------------------------------------------------

def test_real_excerpt_is_recognised():
    assert V.is_voteinstr(TEXT)
    assert V.CAPTION_HEADER[0] == "Brief identification of matter voted on"
    assert legacy_iss.doc_format(TEXT) == "voteinstr"
    assert legacy_iss.detect_format({"a.htm": TEXT}) == "voteinstr"


def test_the_sec_caption_layout_alone_is_not_this_layout():
    cap = TEXT[TEXT.index("excerpt 3"):TEXT.index("excerpt 4")]
    assert "Vote Instruction" not in cap
    assert not V.is_voteinstr(cap)
    assert legacy_iss.doc_format(cap) is None


def test_header_must_be_all_five_labels_in_order_in_one_row():
    assert V.is_voteinstr(_doc(_meeting()))
    swapped = _tr("Proposal Text", "Proponent", "Vote Instruction", "Voted", "Vote Against Management")
    assert not V.is_voteinstr("<TABLE>" + swapped + "</TABLE>")
    assert not V.is_voteinstr("<TABLE>" + _tr("Proponent", "Proposal Text", "Vote Instruction",
                                              "Voted") + "</TABLE>")
    one_line = "<P>Proponent Proposal Text Vote Instruction Voted Vote Against Management</P>"
    assert not V.is_voteinstr(one_line)


def test_other_layouts_are_not_claimed():
    for doc, fmt in (("Issue No.  Description  Proponent  Mgmt Rec  Vote Cast", "issueno"),
                     ("Agenda Number: 1", "proxyedge")):
        assert legacy_iss.doc_format(doc) == fmt
    assert not V.is_voteinstr("Agenda Number: 1 Proponent Vote Instruction")


# -- parsing the real excerpt ------------------------------------------------

def test_real_excerpt_rows():
    rows = V.parse(TEXT)
    st = V.parse_stats(TEXT)
    assert all(tuple(r) == KEYS for r in rows)
    funds = {r["fund_heading"] for r in rows}
    assert funds == {"First Trust EIP Carbon impact etf",
                     "First Trust North American Energy infrastructure FUND",
                     "FT CBOE Vest S&P 500\u00ae Dividend Aristocrats Target Income ETF\u00ae"}
    njr = [r for r in rows if r["issuer_name"] == "New Jersey Resources Corporation"]
    assert [r["proposal_text"] for r in njr][:2] == ["Elect Director Michael A. O'Sullivan",
                                                     "Elect Director Jane M. Kenny"]
    first = njr[0]
    assert (first["ticker"], first["security_id"], first["meeting_date"]) == (
        "NJR", "646025106", "01/25/2023")
    assert (first["proponent"], first["vote"], first["rec"]) == ("Management", "For", "")
    assert first["for_against"] == "No" and first["proposal_id"] == ""
    epd = [r for r in rows if r["ticker"] == "EPD"]
    assert epd and epd[0]["meeting_date"] == "11/22/2022"
    lin = [r for r in rows if r["ticker"] == "LIN"]               # the SEC-caption layout
    assert [r["proposal_text"] for r in lin][:2] == ["Elect Director Stephen F. Angel",
                                                     "Elect Director Sanjiv Lamba"]
    assert len(lin) == 6 and {r["fund_heading"] for r in lin} == {
        "FT CBOE Vest S&P 500\u00ae Dividend Aristocrats Target Income ETF\u00ae"}
    assert (lin[0]["security_id"], lin[0]["meeting_date"]) == ("G5494J103", "07/25/2022")
    assert (lin[0]["proponent"], lin[0]["vote"], lin[0]["for_against"]) == ("Management", "For", "No")
    assert st["meetings"] == 3 and st["other_layout_meeting"] == 0
    assert st["rows"] == len(rows)


def test_every_row_has_a_closed_vocabulary():
    for r in V.parse(TEXT):
        assert r["proponent"] in ("Management", "Shareholder")
        assert r["vote"] in V.VOTES
        assert r["for_against"] in ("Yes", "No")


# -- the closed rules --------------------------------------------------------

def test_basic_synthetic_row():
    rows = V.parse(_doc(_meeting(props=[_prop(), _prop("Shareholder", "Report on X", "Against",
                                                          "Yes", "No")])))
    assert [(r["proponent"], r["vote"], r["proposal_text"]) for r in rows] == [
        ("Management", "For", "Elect Director A"), ("Shareholder", "Against", "Report on X")]


def test_row_without_exactly_five_values_is_dropped_and_counted():
    four = _tr("Shareholder", "&nbsp;", "Report on X", "&nbsp;", "&nbsp;", "&nbsp;", "Yes", "&nbsp;", "No")
    doc = _doc(_meeting(props=[_prop(), four, _prop(text="Second")]))
    assert [r["proposal_text"] for r in V.parse(doc)] == ["Elect Director A", "Second"]
    assert V.parse_stats(doc)["drop_row_columns"] == 1


def test_unknown_values_are_dropped_not_guessed():
    for bad in (_prop(who="Issuer"), _prop(vote="Maybe"), _prop(voted="Maybe"),
                _prop(against="Maybe"), _prop(vote="Yes", voted="For")):
        assert V.parse(_doc(_meeting(props=[bad]))) == []


def test_not_voted_row_is_dropped_and_counted():
    doc = _doc(_meeting(props=[_prop(voted="No")]))
    assert V.parse(doc) == [] and V.parse_stats(doc)["drop_not_voted"] == 1


def test_bad_meeting_identity_kills_the_meeting():
    for bad in (_meeting(date="2023-01-25", props=[_prop()]),
                _meeting(date="31-Feb-23", props=[_prop()]),
                _meeting(date="24-May-2023", props=[_prop()]),    # real typos in the filing
                _meeting(date="23-May 23", props=[_prop()]),
                _meeting(cusip="", props=[_prop()])):
        doc = _doc(bad, _meeting("Good Co", props=[_prop()]))
        assert [r["issuer_name"] for r in V.parse(doc)] == ["Good Co"]


def test_proposal_row_with_no_meeting_is_dropped():
    assert V.parse("<TABLE>" + _prop() + "</TABLE>") == []


def test_empty_ticker_is_kept_empty():
    rows = V.parse(_doc(_meeting(tick="", props=[_prop()])))
    assert rows[0]["ticker"] == ""


def test_fund_heading_paragraph_applies_to_following_meetings():
    doc = ('<P STYLE="border-top: Black 1pt solid; border-bottom: Black 1pt solid; '
           'text-transform: uppercase">First Trust\n  Demo   Fund<SUP>&reg;</SUP></P>'
           "<TABLE>" + _meeting(props=[_prop()]) + "</TABLE>")
    assert V.parse(doc)[0]["fund_heading"] == "First Trust Demo Fund®"


def test_no_activity_paragraph_is_not_a_proposal():
    assert V.parse(TEXT[TEXT.index("excerpt 4"):]) == []


def test_parse_is_deterministic_and_stats_match_rows():
    assert V.parse(TEXT) == V.parse(TEXT)
    assert V.parse_stats(TEXT)["rows"] == len(V.parse(TEXT))


# -- the SEC-caption table of the same filing (contract C) ---------------------

def _caphdr():
    return _tr(*V.CAPTION_HEADER[:1], "&nbsp;", *V.CAPTION_HEADER[1:2], "&nbsp;",
               *V.CAPTION_HEADER[2:3], "&nbsp;", *V.CAPTION_HEADER[3:4], "&nbsp;",
               *V.CAPTION_HEADER[4:])


def _cap_prop(text="Elect Director A", who="Management", voted="Yes", vote="For", against="No"):
    return _tr(text, "&nbsp;", who, "&nbsp;", voted, "&nbsp;", vote, "&nbsp;", against)


def _cap_meeting(issuer="Cap Co", tick="CAP", cusip="G5494J103", date="25-Jul-22", props=(),
                 hdr=None):
    return (_tr(issuer) + _tr(f"Ticker: {tick}") + _tr(f"CUSIP: {cusip}")
            + _tr(f"Shareholder meeting date: {date}") + _tr("&nbsp;")
            + (hdr or _caphdr()) + "".join(props))


def test_caption_meeting_is_read_in_its_own_column_order():
    doc = _doc(_cap_meeting(props=[_cap_prop(), _cap_prop("Report on X", "Shareholder",
                                                          "Yes", "Against", "No")]))
    rows = V.parse(doc)
    assert [(r["proposal_text"], r["proponent"], r["vote"], r["for_against"]) for r in rows] == [
        ("Elect Director A", "Management", "For", "No"),
        ("Report on X", "Shareholder", "Against", "No")]
    assert (rows[0]["issuer_name"], rows[0]["ticker"], rows[0]["security_id"],
            rows[0]["meeting_date"]) == ("Cap Co", "CAP", "G5494J103", "07/25/2022")
    assert V.parse_stats(doc)["meetings"] == 1


def test_both_layouts_in_one_document_dispatch_per_meeting_without_double_reading():
    doc = _doc(_meeting(props=[_prop(text="V one")]), _cap_meeting(props=[_cap_prop("C one")]),
               _meeting("Again", props=[_prop(text="V two")]))
    rows = V.parse(doc)
    assert [r["proposal_text"] for r in rows] == ["V one", "C one", "V two"]
    assert V.parse_stats(doc)["meetings"] == 3


def test_a_header_of_the_wrong_layout_kills_the_meeting():
    # V identity (Primary CUSIP / Meeting Date) with the caption header, and the reverse
    v_ident_cap_hdr = (_tr("Acme") + _tr("Ticker: A") + _tr("Primary CUSIP: 000000000")
                       + _tr("Meeting Date: 25-Jan-23") + _caphdr() + _cap_prop())
    cap_ident_v_hdr = (_tr("Acme") + _tr("Ticker: A") + _tr("CUSIP: 000000000")
                       + _tr("Shareholder meeting date: 25-Jan-23") + _hdr() + _prop())
    for bad in (v_ident_cap_hdr, cap_ident_v_hdr):
        doc = _doc(bad, _cap_meeting("Good", props=[_cap_prop()]))
        assert [r["issuer_name"] for r in V.parse(doc)] == ["Good"]
        assert V.parse_stats(doc)["drop_meeting_identity"] >= 1 or \
            V.parse_stats(doc)["drop_meeting_layout"] >= 1


def test_caption_bad_identity_kills_the_meeting():
    for bad in (_cap_meeting(date="24-May-2023", props=[_cap_prop()]),
                _cap_meeting(date="31-Feb-23", props=[_cap_prop()]),
                _cap_meeting(cusip="", props=[_cap_prop()])):
        doc = _doc(bad, _cap_meeting("Good", props=[_cap_prop()]))
        assert [r["issuer_name"] for r in V.parse(doc)] == ["Good"]


def test_caption_unknown_values_dropped_and_not_voted_counted():
    doc = _doc(_cap_meeting(props=[_cap_prop(who="Issuer"), _cap_prop(vote="Maybe"),
                                   _cap_prop(voted="Maybe"), _cap_prop(against="Maybe"),
                                   _cap_prop(voted="No"), _cap_prop("Kept")]))
    assert [r["proposal_text"] for r in V.parse(doc)] == ["Kept"]
    st = V.parse_stats(doc)
    assert st["drop_row_vocabulary"] == 4 and st["drop_not_voted"] == 1


def test_caption_column_order_is_not_confused_with_the_other_layout():
    # a caption row (text, proponent, voted, vote, against) must never be read as
    # (proponent, text, vote, voted, against)
    doc = _doc(_meeting(props=[_cap_prop()]))
    assert V.parse(doc) == [] and V.parse_stats(doc)["drop_row_vocabulary"] == 1


# -- quarantine ----------------------------------------------------------------

def test_format_starts_quarantined():
    assert V.LEGACY_FORMAT == "voteinstr"
    assert "voteinstr" not in ledger.PROMOTED_LEGACY_FORMATS
