"""A bare '&' in a filer's XML (not escaped as &amp;) must not silently
delete text. lxml's recover mode turns "AT&T INC" into "AT INC" and
"PROCTER & GAMBLE" into "PROCTER  GAMBLE"; the parsers repair the
ampersand first, so the filed text survives."""
from hypothesis import given, settings
from hypothesis import strategies as st

from glasshouse.ingest import nport, npx, thirteenf, xmlsafe


def test_npx_keeps_bare_ampersand_text(tmp_path):
    p = tmp_path / "v.xml"
    p.write_text('<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/npx">'
                 "<proxyVoteTable><proxyTable><issuerName>AT&T INC</issuerName>"
                 "<voteDescription>Report on Climate & Lobbying &amp; More</voteDescription>"
                 "<vote><voteRecord><howVoted>FOR</howVoted><sharesVoted>1</sharesVoted>"
                 "</voteRecord></vote></proxyTable></proxyVoteTable></edgarSubmission>")
    rows = list(npx.iter_vote_rows(p))
    assert rows[0].issuer_name == "AT&T INC"
    assert rows[0].vote_description == "Report on Climate & Lobbying & More"


def test_13f_keeps_bare_ampersand_text(tmp_path):
    p = tmp_path / "i.xml"
    p.write_text('<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">'
                 "<infoTable><nameOfIssuer>S&P GLOBAL INC</nameOfIssuer><cusip>78409V104</cusip>"
                 "<value>1</value></infoTable></informationTable>")
    assert [h["issuer_name"] for h in thirteenf.iter_holdings(p)] == ["S&P GLOBAL INC"]


def test_nport_keeps_bare_ampersand_text(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text('<edgarSubmission xmlns="http://www.sec.gov/edgar/nport"><invstOrSecs>'
                 "<invstOrSec><name>PROCTER & GAMBLE CO</name><cusip>742718109</cusip>"
                 "</invstOrSec></invstOrSecs></edgarSubmission>")
    assert [h["issuer_name"] for h in nport.iter_positions(p)] == ["PROCTER & GAMBLE CO"]


def test_wellformed_file_is_parsed_in_place(tmp_path):
    p = tmp_path / "ok.xml"
    p.write_text("<r>AT&amp;T &#38; &lt;x&gt; &#x26;</r>")
    assert xmlsafe.repaired(p) == p
    assert not list(tmp_path.glob("*.repaired*"))


def test_repair_is_logged(tmp_path, caplog):
    p = tmp_path / "bad.xml"
    p.write_text("<r>AT&T</r>")
    out = xmlsafe.repaired(p)
    assert out != p and out.read_text() == "<r>AT&amp;T</r>"
    assert "bare '&'" in caplog.text and "bad.xml" in caplog.text


_piece = st.sampled_from(["a", " ", "&", "&amp;", "&lt;", "&#38;", "&#x26;", "&am", ";", "<b>", "</b>", "é"])


@settings(max_examples=300, deadline=None)
@given(st.lists(_piece, max_size=60), st.integers(min_value=1, max_value=9))
def test_streaming_repair_equals_whole_file_repair(tmp_path_factory, pieces, chunk):
    """Chunk boundaries must never change the result (an '&amp;' split across two
    reads is still an entity; a bare '&' at a boundary is still repaired)."""
    text = "<r>" + "".join(pieces) + "</r>"
    d = tmp_path_factory.mktemp("h")
    p = d / "f.xml"
    p.write_bytes(text.encode())
    out = xmlsafe.repaired(p, chunk_size=chunk)
    assert out.read_bytes() == xmlsafe.BARE_AMP.sub(b"&amp;", text.encode())
