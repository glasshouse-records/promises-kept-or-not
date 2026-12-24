"""Comparisons the engine must not get backwards or widen silently (audit 2026-12-23)."""

import pytest

from glasshouse import engine, ledger
from glasshouse.engine import is_rollback


@pytest.fixture
def eng(tmp_path):
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m','Manager')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, source_url, "
              "retrieval_date) VALUES ('A','1','m','N-PX','https://e','2026-01-01')")

    def vote(issuer, cusip, day, text, how):
        c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, "
                  "vote_description, vote_source, how_voted, shares_voted) "
                  "VALUES ('A',?,?,?,?,'SECURITY HOLDER',?,10)", (issuer, cusip, day, text, how))

    vote("FORD MOTOR CO", "F1", "05/01/2024", "Report on Climate Transition Plan", "FOR")
    vote("FORD MOTOR CO", "F1", "05/01/2025", "Rescind Climate Transition Plan", "AGAINST")
    vote("HARTFORD FINANCIAL", "H1", "05/01/2024", "Report on Climate Lobbying", "FOR")
    vote("ACME INC", "C1", "05/01/2024", "Executive Compensation Plan Policy Board Diversity", "FOR")
    vote("ACME INC", "C1", "05/01/2025", "Executive Compensation Plan Policy Board", "AGAINST")
    vote("ACME INC", "C1", "05/01/2024", "Report on Climate Lobbying", "FOR")
    vote("ACME INC", "C1", "05/01/2025", "Report on Climate Lobbying", "AGAINST")
    c.commit()
    engine.build(tmp_path / "l.db", tmp_path / "e.db", {})
    return engine.Engine(tmp_path / "e.db", tmp_path / "l.db")


def test_opposite_requests_are_not_a_change_of_mind(eng):
    titles = {(p["from"]["proposal"], p["to"]["proposal"])
              for p in eng.reversals("m")["result"]["pairs"]}
    assert ("Report on Climate Transition Plan", "Rescind Climate Transition Plan") not in titles
    assert ("Report on Climate Lobbying", "Report on Climate Lobbying") in titles   # a real one


def test_an_item_with_a_theme_is_not_paired_with_one_without(eng):
    assert all("Compensation" not in p["to"]["proposal"]
               for p in eng.reversals("m")["result"]["pairs"])


@pytest.mark.parametrize("tool, args", [("company", {"name": "ford"}),
                                        ("proposals", {"company": "Ford"}),
                                        ("voting_record", {"institution": "m", "company": "FORD"})])
def test_a_company_name_matches_whole_words_and_says_which_companies(eng, tool, args):
    env = getattr(eng, tool)(**args)
    assert "HARTFORD" not in str(env)
    assert any("FORD MOTOR CO" in c for c in env["caveats"])


def test_a_company_can_still_be_found_by_cusip_and_by_part_of_its_name(eng):
    assert eng.proposals(company="H1")["result"]["matching"] == 1
    assert eng.proposals(company="hartford fin")["result"]["matching"] == 0
    assert eng.proposals(company="Hartford")["result"]["matching"] == 1


@pytest.mark.parametrize("bad", ["", "last May", "2024-13-01", "2024", None])
def test_a_policy_date_that_is_no_date_is_refused(eng, bad):
    with pytest.raises(ValueError):
        eng.policy_in_force("m", bad)


@pytest.mark.parametrize("text", [
    "Advisory vote on stockholder proposal to end participation in the Human Rights Campaign's "
    "Corporate Equality Index",
    "Shareholder Proposal Regarding Participation in Human Rights Campaign's Corporate Equality Index",
    "Report on Humanitarian Risks Due to Climate Change Policies",
    "Report on Return on Investment of Emission Reduction Goals",
    "Report on Congruence of Security, Resiliency, and Climate Initiatives",
])
def test_requests_against_a_theme_are_not_counted_as_support_for_it(text):
    assert is_rollback(text)


@pytest.mark.parametrize("text", [
    "Report on Human Rights Risks in the Supply Chain", "Adopt Emission Reduction Goals",
    "Report on Climate Change Policies", "Report on Investment in Emission Reduction",
    "Report on Congruence of Lobbying with Climate Goals", "Adopt GHG Emissions Reduction Targets",
])
def test_genuine_requests_still_count(text):
    assert not is_rollback(text)
