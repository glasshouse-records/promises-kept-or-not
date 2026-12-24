"""Tests for 13-F parsing, the outreach queue guardrails, the non-response
ledger, the event-alert join, and the static site build."""



from glasshouse.ingest.thirteenf import iter_holdings

FIXTURE_13F = """<?xml version="1.0"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable>
    <nameOfIssuer>ORACLE CORP</nameOfIssuer>
    <titleOfClass>COM</titleOfClass>
    <cusip>68389X105</cusip>
    <value>7100000000</value>
    <shrsOrPrnAmt><sshPrnamt>41000000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
    <investmentDiscretion>SOLE</investmentDiscretion>
    <votingAuthority><Sole>41000000</Sole><Shared>0</Shared><None>0</None></votingAuthority>
  </infoTable>
</informationTable>"""


def test_13f_parser(tmp_path):
    p = tmp_path / "infotable.xml"
    p.write_text(FIXTURE_13F)
    rows = list(iter_holdings(p))
    assert len(rows) == 1
    assert rows[0]["cusip"] == "68389X105"
    assert rows[0]["value_usd"] == 7_100_000_000
    assert rows[0]["voting_sole"] == 41_000_000


_POLICY_FILLER = ("General provisions on proxy operations, ballot processing "
                  "and record-keeping apply across all funds and accounts. " * 10)
_POLICY_CLIMATE = ("We are committed to robust climate risk oversight and support "
                   "emissions reduction at the companies our funds hold.")
