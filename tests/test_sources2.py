"""Tests for N-PORT parsing, Fed CSV mapping, CourtListener allegation
invariant, and the digest renderer."""


from glasshouse.ingest import fed
from glasshouse.ingest.nport import iter_positions

NPORT_FIXTURE = """<?xml version="1.0"?>
<edgarSubmission xmlns="http://www.sec.gov/edgar/nport">
  <!-- comment nodes must not break parsing -->
  <formData><invstOrSecs>
    <invstOrSec>
      <name>ORACLE CORP</name>
      <lei>1Z4GXXU7ZHVWFCD8TV52</lei>
      <title>Oracle Corporation</title>
      <cusip>68389X105</cusip>
      <identifiers><isin value="US68389X1054"/></identifiers>
      <balance>41000000.00</balance>
      <valUSD>7100000000.00</valUSD>
      <pctVal>2.41</pctVal>
    </invstOrSec>
  </invstOrSecs></formData>
</edgarSubmission>"""

FED_CSV = (
    '"Effective Date","Termination Date","Individual","Banking Organization","Action","URL","Note"\n'
    '"01/15/2025","","","Examplebank Corp","Written Agreement",'
    '"https://www.federalreserve.gov/x.pdf","Capital plan deficiencies"\n'
)


def test_nport_streaming_parser(tmp_path):
    p = tmp_path / "primary_doc.xml"
    p.write_text(NPORT_FIXTURE)
    rows = list(iter_positions(p))
    assert len(rows) == 1
    r = rows[0]
    assert r["cusip"] == "68389X105" and r["isin"] == "US68389X1054"
    assert r["lei"] == "1Z4GXXU7ZHVWFCD8TV52"
    assert r["value_usd"] == 7_100_000_000 and r["shares"] == 41_000_000.0


def test_fed_csv_mapping(monkeypatch):
    class Resp:
        content = FED_CSV.encode()
    monkeypatch.setattr(fed.http, "get", lambda *a, **k: Resp())
    actions = fed.fetch()
    assert len(actions) == 1
    a = actions[0]
    assert a.agency == "Federal Reserve"
    assert a.company_name == "Examplebank Corp"
    assert a.action_date == "2025-01-15"
    assert a.resolution_type == "administrative_action"
    assert "Written Agreement" in a.description
    assert a.source_url.endswith(".pdf")
