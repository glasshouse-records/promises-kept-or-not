from pathlib import Path

from glasshouse.ingest.npx import iter_vote_rows, parse_cover

FIXTURES = Path(__file__).parent / "fixtures"


def test_streaming_parser_yields_one_row_per_vote_record():
    rows = list(iter_vote_rows(FIXTURES / "npx_sample.xml"))
    # 2 voteRecords in table 1 + 1 in table 2 + 1 notes-only table = 4 rows
    assert len(rows) == 4

    oracle = [r for r in rows if r.issuer_name == "ORACLE CORP"]
    assert len(oracle) == 2, "MULTIPLE voteRecord elements must all be parsed"
    assert {r.how_voted for r in oracle} == {"AGAINST", "FOR"}
    assert all(r.cusip == "68389X105" for r in oracle)
    assert all(r.management_recommendation == "AGAINST" for r in oracle)
    assert oracle[0].vote_description.startswith("Shareholder proposal")

    msft = [r for r in rows if r.issuer_name == "MICROSOFT CORP"][0]
    assert msft.shares_voted == 9_000_000
    assert msft.shares_on_loan == 120.5
    assert msft.category_type == "DIRECTOR ELECTIONS"
    assert msft.vote_series == "S000004358"


def test_notes_only_proxy_table_still_recorded():
    rows = list(iter_vote_rows(FIXTURES / "npx_sample.xml"))
    notes = [r for r in rows if r.issuer_name == "NOTES ONLY HOLDINGS PLC"]
    assert len(notes) == 1
    assert notes[0].how_voted == ""


def test_max_tables_limits_work():
    rows = list(iter_vote_rows(FIXTURES / "npx_sample.xml", max_tables=1))
    assert {r.issuer_name for r in rows} == {"ORACLE CORP"}


def test_cover_parse_detects_notice_and_series_leis():
    cover = parse_cover((FIXTURES / "npx_cover_notice.xml").read_bytes())
    assert cover.is_notice_only
    assert cover.reporting_person == "iShares Trust"
    assert cover.period_of_report == "06/30/2025"
    assert len(cover.series) == 2
    assert cover.series[0] == {
        "series_id": "S000004357",
        "name": "iShares 1-3 Year Treasury Bond ETF",
        "lei": "549300W0WX9TL4G6HM56",
    }


# ── Mutation-testing gaps (scripts/mutate.sh ingest/npx) ─────────────────────

def _xml(tmp_path, body, name="vt.xml"):
    p = tmp_path / name
    p.write_text('<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/npx">'
                 f"<proxyVoteTable>{body}</proxyVoteTable></edgarSubmission>")
    return p


def _table(issuer, *, extra="", records=""):
    return f"<proxyTable><issuerName>{issuer}</issuerName>{extra}{records}</proxyTable>"


def _rec(how, shares, mgmt="FOR"):
    return (f"<voteRecord><howVoted>{how}</howVoted><sharesVoted>{shares}</sharesVoted>"
            f"<managementRecommendation>{mgmt}</managementRecommendation></voteRecord>")


def test_every_vote_row_field_is_read_from_its_own_element(tmp_path):
    """isin, meeting_date and vote_source were never asserted: blanking them
    or reading the wrong element name survived mutation."""
    from glasshouse.ingest.npx import VoteRow
    p = _xml(tmp_path, _table(
        "ACME CORP",
        extra=("<cusip>00099x105</cusip><isin>us00099x1050</isin>"
               "<meetingDate>05/01/2025</meetingDate><voteDescription>Elect A</voteDescription>"
               "<voteCategories><voteCategory><categoryType>DIRECTOR ELECTIONS</categoryType>"
               "</voteCategory></voteCategories><voteSource>ISSUER</voteSource>"
               "<sharesOnLoan>10</sharesOnLoan><voteSeries>S000000001</voteSeries>"),
        records=_rec("AGAINST", "1,234.5", mgmt="FOR")))
    assert list(iter_vote_rows(p)) == [VoteRow(
        issuer_name="ACME CORP", cusip="00099X105", isin="US00099X1050",
        meeting_date="05/01/2025", vote_description="Elect A",
        category_type="DIRECTOR ELECTIONS", vote_source="ISSUER", shares_on_loan=10.0,
        vote_series="S000000001", how_voted="AGAINST", shares_voted=1234.5,
        management_recommendation="FOR")]


def test_missing_blank_or_garbled_values_are_empty_never_invented(tmp_path):
    """A share count that is blank or unparseable is 0.0, a missing or empty
    element is "": a parser default must never fabricate a value."""
    p = _xml(tmp_path, _table("BETA PLC", extra="<isin/><meetingDate></meetingDate>",
                              records=_rec("FOR", "") + _rec("FOR", "n/a") + _rec("", "7")))
    rows = list(iter_vote_rows(p))
    assert [r.shares_voted for r in rows] == [0.0, 0.0, 7.0]
    assert [r.how_voted for r in rows] == ["FOR", "FOR", ""]
    assert {(r.isin, r.meeting_date, r.cusip, r.vote_source, r.shares_on_loan) for r in rows} == {
        ("", "", "", "", 0.0)}


def test_max_tables_counts_every_table_and_flags_truncation(tmp_path):
    p = _xml(tmp_path, "".join(_table(f"CO{i}", records=_rec("FOR", i)) for i in range(4)))
    state = {}
    assert [r.issuer_name for r in iter_vote_rows(p, max_tables=2, state=state)] == ["CO0", "CO1"]
    assert state == {"truncated": True}
    state = {}
    assert len(list(iter_vote_rows(p, max_tables=4, state=state))) == 4
    assert state == {}                       # nothing left unread: not truncated


def test_a_malformed_exhibit_still_yields_its_votes(tmp_path):
    """EDGAR exhibits are occasionally not well-formed (an unescaped '&').
    The parser recovers rather than dropping the whole exhibit."""
    p = _xml(tmp_path, _table("AT&T INC", records=_rec("FOR", "5")))
    rows = list(iter_vote_rows(p))
    assert [(r.how_voted, r.shares_voted) for r in rows] == [("FOR", 5.0)]


_COVER = b"""<?xml version="1.0"?>
<edgarSubmission xmlns="http://www.sec.gov/edgar/npx">
  <headerData><filerInfo><filer><issuerCredentials><cik>0000012345</cik></issuerCredentials>
  </filer><name>Filing Agent LLC</name></filerInfo></headerData>
  <formData>
    <coverPage><reportType></reportType><periodOfReport>06/30/2025</periodOfReport>
      <reportingPerson><name>Example Trust</name></reportingPerson></coverPage>
    <seriesPage><seriesDetails>
      <seriesReports><idOfSeries>S000000001</idOfSeries><nameOfSeries></nameOfSeries></seriesReports>
      <seriesReports><nameOfSeries>Named Only Fund</nameOfSeries></seriesReports>
      <seriesReports><leiOfSeries>LEI-ONLY</leiOfSeries></seriesReports>
    </seriesDetails></seriesPage>
  </formData>
</edgarSubmission>"""


def test_cover_fields_come_from_their_own_elements():
    cover = parse_cover(_COVER)
    assert cover.report_type == "" and not cover.is_notice_only
    assert cover.period_of_report == "06/30/2025"       # not the first text in the file
    assert cover.reporting_person == "Example Trust"   # not the first <name> in the file
    # A series needs an id OR a name; missing parts are "", never a placeholder.
    assert cover.series == [
        {"series_id": "S000000001", "name": "", "lei": ""},
        {"series_id": "", "name": "Named Only Fund", "lei": ""},
    ]


def test_vote_table_exhibits_are_the_xml_files_other_than_cover_and_renderings(monkeypatch):
    from glasshouse.ingest import npx

    class F:
        directory_url = "https://www.sec.gov/Archives/edgar/data/1/000000000125000001"
    listing = [{"name": "primary_doc.xml"}, {"name": "xslFormN-PX_X01/primary_doc.xml"},
               {"name": "readme.txt"}, {"name": "VoteTable1.XML"}, {"name": ""}, {},
               {"name": "xslForm_votes.xml"}, {"name": "votes2.xml"}]
    monkeypatch.setattr(npx, "filing_directory", lambda filing: listing if filing is F else [])
    assert npx.find_vote_table_exhibits(F) == [
        f"{F.directory_url}/VoteTable1.XML", f"{F.directory_url}/votes2.xml"]
    monkeypatch.setattr(npx, "filing_directory", lambda filing: [])
    assert npx.find_vote_table_exhibits(F) == []        # cover-only notice filing
