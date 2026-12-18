"""Accuracy audit: sampler frame/determinism, independent XML matcher, exact bound."""

from hypothesis import given, settings
from hypothesis import strategies as st

from glasshouse import audit, ledger

NPX = """<?xml version="1.0" encoding="UTF-8"?>
<npx xmlns="http://www.sec.gov/edgar/npx" xmlns:c="http://www.sec.gov/edgar/common">
 <proxyVoteTable>
  <proxyTable>
   <issuerName>ACME CORP</issuerName><cusip>000000AA1</cusip>
   <meetingDate>06/30/2024</meetingDate>
   <voteDescription>Elect Director Jane Doe</voteDescription>
   <voteSeries>S000001</voteSeries>
   <voteRecord><howVoted>FOR</howVoted><sharesVoted>1,500.5</sharesVoted>
     <managementRecommendation>FOR</managementRecommendation></voteRecord>
  </proxyTable>
  <proxyTable>
   <issuerName>BETA INC</issuerName><cusip>000000BB2</cusip>
   <meetingDate>07/01/2024</meetingDate>
   <voteDescription>Ratify auditors</voteDescription>
   <voteRecord><howVoted>AGAINST</howVoted><sharesVoted>10</sharesVoted>
     <managementRecommendation>FOR</managementRecommendation></voteRecord>
   <voteRecord><howVoted>FOR</howVoted><sharesVoted>20</sharesVoted>
     <managementRecommendation>FOR</managementRecommendation></voteRecord>
  </proxyTable>
 </proxyVoteTable>
</npx>"""

LINE = {"id": 1, "issuer_name": "ACME CORP", "cusip": "000000AA1",
        "meeting_date": "06/30/2024", "vote_description": "Elect Director Jane Doe",
        "vote_series": "S000001", "how_voted": "FOR", "shares_voted": 1500.5,
        "management_recommendation": "FOR"}


def _ledger(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO filings (accession, cik, form_type, source_url, retrieval_date) "
              "VALUES ('A','1','N-PX','https://e/1/A','2026-06-11')")
    rows = []
    for i in range(1, 301):
        dup = 1 if i % 5 == 0 else 0
        legacy = "proxyedge" if i % 3 == 0 else None
        src = "legacy_html" if i % 7 == 0 else ""      # single-parser quarantine
        rows.append(("A", f"I{i}", "FOR", 1.0, dup, legacy, src))
    c.executemany("INSERT INTO votes (accession, issuer_name, how_voted, shares_voted, "
                  "is_duplicate, legacy_format, vote_source) VALUES (?,?,?,?,?,?,?)", rows)
    c.commit()
    return c


def test_sampler_deterministic_per_seed(tmp_path):
    c = _ledger(tmp_path)
    a, fa = audit.sample_stratum(c, "xml", 20, seed=7)
    b, fb = audit.sample_stratum(c, "xml", 20, seed=7)
    d, _ = audit.sample_stratum(c, "xml", 20, seed=8)
    assert [r["id"] for r in a] == [r["id"] for r in b] and fa == fb
    assert [r["id"] for r in a] != [r["id"] for r in d]
    assert len({r["id"] for r in a}) == 20


def test_sampler_never_draws_duplicate_or_quarantined(tmp_path):
    c = _ledger(tmp_path)
    for stratum in ("xml", "legacy"):
        rows, frame = audit.sample_stratum(c, stratum, 10_000, seed=1)   # take whole frame
        assert len(rows) == frame
        for r in rows:
            v = c.execute("SELECT is_duplicate, vote_source, legacy_format FROM votes "
                          "WHERE id=?", (r["id"],)).fetchone()
            assert v["is_duplicate"] == 0 and v["vote_source"] != "legacy_html"
            assert (v["legacy_format"] is None) == (stratum == "xml")


def test_matcher_finds_record_and_flags_changed_shares(tmp_path):
    p = tmp_path / "f.xml"
    p.write_text(NPX)
    assert audit.check_xml(p, [LINE])[1] == ("MATCH", [])
    bad = {**LINE, "shares_voted": 1500.0}
    status, fields = audit.check_xml(p, [bad])[1]
    assert status == "MISMATCH" and fields == ["shares_voted"]
    assert audit.check_xml(p, [{**LINE, "cusip": "999999ZZ9", "issuer_name": "NOPE",
                                "vote_description": "other", "how_voted": "ABSTAIN",
                                "shares_voted": 3}])[1][0] == "NOT_FOUND"


def test_matcher_picks_the_right_record_among_several(tmp_path):
    p = tmp_path / "f.xml"
    p.write_text(NPX)
    beta = {"id": 2, "issuer_name": "BETA INC", "cusip": "000000BB2", "meeting_date": "7/1/2024",
            "vote_description": "Ratify auditors", "vote_series": "", "how_voted": "FOR",
            "shares_voted": 20.0, "management_recommendation": "FOR"}
    assert audit.check_xml(p, [beta])[2] == ("MATCH", [])


def test_clopper_pearson_known_values():
    assert abs(audit.clopper_pearson_upper(0, 400) - 0.0092) < 0.0001
    assert abs(audit.clopper_pearson_upper(0, 100) - 0.0362) < 0.0005
    assert abs(audit.clopper_pearson_upper(1, 400) - 0.0139) < 0.0005
    assert audit.clopper_pearson_upper(5, 5) == 1.0


# No deadline: the exact binomial bound is slow on a busy machine (1.4 s seen 2026-12-18).
@settings(deadline=None)
@given(st.integers(0, 99), st.integers(100, 300))
def test_bound_monotonic_in_errors_and_covers_rate(k, n):
    assert audit.clopper_pearson_upper(k, n) <= audit.clopper_pearson_upper(k + 1, n)
    assert audit.clopper_pearson_upper(k, n) >= k / n


def test_shipped_filter_is_the_release_filter():
    from glasshouse.publish import PUBLIC_TABLES
    assert PUBLIC_TABLES["votes"].endswith(audit.shipped_sql())


def test_legacy_frequency_vote_written_in_words_matches_normalised_value():
    """Filings print 'One Year'; the dataset stores '1 YEAR'. Same vote, not a mismatch."""
    from glasshouse import audit
    text = ("NCR CORPORATION Ticker: NCR Meeting Date: MAY 16, 2023 "
            "3 Advisory Vote on Say on Pay Frequency One Year One Year Management")
    for stored in ("1 YEAR", "2 YEARS", "3 YEARS"):
        word = {"1 YEAR": "One Year", "2 YEARS": "Two Years", "3 YEARS": "Three Years"}[stored]
        status, _ = audit.check_legacy_text(text.replace("One Year", word),
                                            {"issuer_name": "NCR CORPORATION", "how_voted": stored})
        assert status == "MATCH", stored


def test_unreachable_filing_is_unchecked_not_an_error(tmp_path):
    """A failed download says nothing about the data: it is excluded from the rate."""
    import csv
    import json

    from glasshouse import audit
    (tmp_path / "meta.json").write_text(json.dumps(
        {"seed": 1, "strata": {"xml": {"frame_size": 10, "n": 3}}}))
    with open(tmp_path / "results.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, ["vote_id", "stratum", "status", "fields", "url", "strength"])
        w.writeheader()
        w.writerow({"vote_id": 1, "stratum": "xml", "status": "MATCH", "fields": "", "url": "u", "strength": "full"})
        w.writerow({"vote_id": 2, "stratum": "xml", "status": "MATCH", "fields": "", "url": "u", "strength": "full"})
        w.writerow({"vote_id": 3, "stratum": "xml", "status": "UNCHECKED",
                    "fields": "fetch_error:RetryError", "url": "u", "strength": "full"})
    s = audit.build_summary(tmp_path)["strata"]["xml"]
    assert s["checked"] == 2 and s["errors"] == 0 and s["unchecked"] == 1


def test_accuracy_doc_states_only_what_was_sampled():
    """No label claim when no labels were drawn; the reproduce line carries the real sizes."""
    from glasshouse import audit
    s = {"seed": 7, "release": "2026-11-29", "sizes": {"xml": 400, "legacy": 100, "labels": 0},
         "strata": {"xml": {"frame_size": 10, "checked": 400, "errors": 0,
                            "error_rate": 0.0, "upper_95": 0.0092}}}
    doc = audit.render_accuracy(s, "data/audit/x/")
    assert "human judged" not in doc and "not sampled" in doc
    assert "--n 400 --n-legacy 100 --n-labels 0 --seed 7" in doc


def test_unsupported_label_is_not_a_pass(tmp_path):
    """A label the evidence cannot prove is reported, and a strict bound counts it as wrong;
    UNCHECKED labels are left out of the denominator."""
    import csv
    import json
    (tmp_path / "meta.json").write_text(json.dumps({"seed": 1, "strata": {}, "labels": 4}))
    (tmp_path / "results.csv").write_text("stratum,status\n")
    with open(tmp_path / "labels.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, ["vote_id", "verdict"])
        w.writeheader()
        w.writerows([{"vote_id": 1, "verdict": "CORRECT"}, {"vote_id": 2, "verdict": "CORRECT"},
                     {"vote_id": 3, "verdict": "UNSUPPORTED"}, {"vote_id": 4, "verdict": "UNCHECKED"}])
    a = audit.build_summary(tmp_path)["strata"]["attribution"]
    assert a["checked"] == 3 and a["errors"] == 0 and a["unsupported"] == 1 and a["unchecked"] == 1
    assert a["upper_95_strict"] == audit.clopper_pearson_upper(1, 3) > a["upper_95"]
    doc = audit.render_accuracy({"seed": 1, "sizes": {"labels": 4},
                                 "strata": {"attribution": a}}, "d/")
    assert "1 could not be proven" in doc
