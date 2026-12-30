"""What an independent attacker got past the vote counting on 2026-12-24, kept as tests."""

from types import SimpleNamespace

import pytest

from glasshouse import dataset, engine, http, ledger, release
from glasshouse.ingest import npx
from glasshouse.ingest.edgar import Filing

ASK = "Report on climate transition plan"


class World:
    def __init__(self, folder):
        self.folder, self.c = folder, ledger.connect(folder / "l.db")

    def filing(self, acc, form="N-PX", day="2026-08-28", period="06/30/2026", inst="m", cik="1"):
        self.c.execute("INSERT OR IGNORE INTO institutions (id, display_name) VALUES (?,?)",
                       (inst, inst.title()))
        self.c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, filing_date,"
                       " period_of_report, source_url, retrieval_date) VALUES (?,?,?,?,?,?,"
                       "'https://e','2026-12-01')", (acc, cik, inst, form, day, period))

    def vote(self, acc, how, text=ASK, cusip="30231G102", name="Exxon", fund="S1", day="05/27/2026",
             shares=100):
        self.c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, "
                       "vote_description, vote_series, how_voted, shares_voted, vote_source) "
                       "VALUES (?,?,?,?,?,?,?,?,'SECURITY HOLDER')",
                       (acc, name, cusip, day, text, fund, how, shares))

    def counted(self):
        self.c.commit()
        ledger.dedupe_votes(self.c)
        return [tuple(r) for r in self.c.execute(
            "SELECT accession, issuer_name, how_voted FROM votes WHERE is_duplicate=0 ORDER BY id")]

    def engine(self):
        self.c.commit()
        engine.build(self.folder / "l.db", self.folder / "e.db", {})
        return engine.Engine(self.folder / "e.db", self.folder / "l.db")


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_a_withheld_vote_is_read_however_the_filer_spells_it(w):
    """Vanguard's outside advisers file "Withheld", MFS "WITHOLD": 20 decisions said "no vote"."""
    w.filing("O")
    for i, how in enumerate(("Withheld", "WITHOLD", "Withhold", "None")):
        w.vote("O", how, cusip=f"{i}0231G102", name=f"Co{i}")
    got = w.engine().db.execute("SELECT position FROM proposals ORDER BY issuer_name").fetchall()
    assert [r[0] for r in got] == ["AGAINST", "AGAINST", "AGAINST", "NONE"]


def test_a_donation_to_a_president_is_no_request_for_lobbying_disclosure():
    for text in ("Shareholder Proposal Regarding Political Donations to Facilitate Lobbying",
                 "Donate SEK 1 Billion to Donald Trump's Administration to Facilitate Lobbying"):
        assert engine.is_rollback(text), text
    assert not engine.is_rollback("Shareholder Proposal Regarding Report on Political Donations and Lobbying")


# ---------------------------------------------------------------- amendments

def test_an_amendment_filed_the_same_day_with_a_lower_number_still_replaces(w):
    w.filing("0009999999-26-000001")
    w.filing("0001111111-26-000009", "N-PX/A")
    w.vote("0009999999-26-000001", "FOR")
    w.vote("0001111111-26-000009", "AGAINST")
    assert [v[2] for v in w.counted()] == ["AGAINST"]


def test_one_period_written_two_ways_is_one_period(w):
    w.filing("O", period="06/30/2026")
    w.filing("P", "N-PX/A", "2026-09-28", period="2026-06-30")
    w.vote("O", "FOR")
    w.vote("P", "AGAINST")
    assert [v[2] for v in w.counted()] == ["AGAINST"]


def test_an_amendment_that_corrects_one_fund_of_three_replaces_that_fund_only(w):
    w.filing("O")
    w.filing("P", "N-PX/A", "2026-09-28")
    for i in range(10):
        for fund in ("S1", "S2", "S3"):
            w.vote("O", "FOR", name=f"Co{i}", cusip=f"BAD{i}", fund=fund)
        w.vote("P", "AGAINST", name=f"Co{i}", cusip=f"GOOD{i}")
    kept = w.counted()
    assert sum(v[0] == "P" for v in kept) == 10
    assert sum(v[0] == "O" for v in kept) == 20               # S2 and S3 stay, S1 is replaced


def test_a_placeholder_for_a_missing_cusip_is_no_company(w):
    w.filing("O")
    w.filing("P", "N-PX/A", "2026-09-28")
    for i in range(10):
        w.vote("O", "FOR", name=f"Foreign{i}", cusip="000000000", text=f"Item {i}")
        w.vote("P", "FOR", name=f"Foreign{i}" if i < 9 else "NewCo", cusip="000000000",
               text=f"Item {i}")
    assert ("O", "Foreign9", "FOR") in w.counted()


# ---------------------------------------------------------------- a failed read erases nothing

COVER = (b"<edgarSubmission><reportType>FUND VOTING REPORT</reportType><periodOfReport>06/30/2026"
         b"</periodOfReport></edgarSubmission>")
TABLE = ('<proxyVoteTable xmlns="http://www.sec.gov/edgar/document/npxproxy/informationtable">'
         "<proxyTable><issuerName>Exxon</issuerName><cusip>30231G102</cusip><meetingDate>05/27/2026"
         "</meetingDate><voteDescription>x</voteDescription><vote><voteRecord><howVoted>FOR"
         "</howVoted><sharesVoted>1 234</sharesVoted></voteRecord></vote></proxyTable>"
         "</proxyVoteTable>")


@pytest.mark.parametrize("names, body", [([], TABLE), (["v.xml"], "<html><body>Slow down</body></html>")])
def test_an_empty_or_wrong_answer_from_the_sec_erases_no_votes(w, monkeypatch, names, body):
    f = Filing("1", "M", "N-PX", "2026-08-28", "2026-06-30", "0000000001-26-000001")
    now = {"names": ["v.xml"], "body": TABLE}
    monkeypatch.setattr(npx, "list_filings", lambda *a, **k: [f])
    monkeypatch.setattr(http, "get", lambda url, **k: SimpleNamespace(content=COVER))
    monkeypatch.setattr(npx, "filing_directory", lambda _f: [{"name": n} for n in now["names"]])

    def download(url, dest, **k):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(now["body"])
        return dest
    monkeypatch.setattr(http, "download", download)

    def held():
        return [tuple(r) for r in w.c.execute("SELECT accession, shares_voted FROM votes")]
    now.update(names=names, body=body)
    assert npx.ingest_npx(w.c, "1")["failed"] == 1 and not held()
    now.update(names=["v.xml"], body=TABLE)
    npx.ingest_npx(w.c, "1")                                  # tried again, not skipped for ever
    assert held() == [(f.accession_number, 1234)]
    now.update(names=names, body=body)
    assert npx.ingest_npx(w.c, "1", reingest={f.accession_number})["failed"] == 1
    assert held() == [(f.accession_number, 1234)]


# ---------------------------------------------------------------- 13-F units

def _positions(w, acc, cik, scale):
    w.filing(acc, "13F-HR", inst=f"i{cik}", cik=cik)
    w.c.executemany("INSERT INTO holdings (accession, issuer_name, cusip, value_usd, shares, "
                    "shares_type) VALUES (?,'X',?,?,1000,'SH')",
                    [(acc, f"C{i}", int((i + 10) * 1000 * scale)) for i in range(25)])


def test_the_right_filer_is_not_corrected_to_match_a_wrong_one(w):
    _positions(w, "RIGHT", "1", 1)
    _positions(w, "WRONG", "2", 1000)
    before = w.c.execute("SELECT SUM(value_usd) FROM holdings").fetchone()[0]
    assert ledger.correct_13f_units(w.c) == []
    assert w.c.execute("SELECT SUM(value_usd) FROM holdings").fetchone()[0] == before


def test_an_error_nobody_can_confirm_blocks_the_release(w):
    _positions(w, "ALONE", "1", 0.001)
    assert ledger.correct_13f_units(w.c) == []
    assert any("ALONE" in b for b in ledger.promotion_blockers(w.c))


# ---------------------------------------------------------------- which way a proposal points

def _meetings(w, hidden="Audit of the Board Diversity Policy"):
    """Four usual supporters and one firm under test. 25 clear requests, then one item whose
    title sounds friendly although no supporter backed it."""
    for i, who in enumerate(("a", "b", "c", "d", "tested")):
        w.filing(f"N{who}", inst=who, cik=str(i + 1))
        for n in range(55):
            w.vote(f"N{who}", "FOR" if who != "tested" else "AGAINST", cusip=f"{n:06d}AA1",
                   name=f"Company {n}", text="Report on board diversity")
        w.vote(f"N{who}", "AGAINST", cusip="911312106", name="UPS", text=hidden)


@pytest.mark.parametrize("hidden", [
    "Audit of the Board Diversity Policy", "Financial Statement Assumptions and Board Diversity"])
def test_an_item_its_usual_supporters_rejected_is_not_a_vote_against_the_cause(w, hidden):
    _meetings(w, hidden)
    t = w.engine().voting_record("tested", theme="board-diversity")["result"]["overall"]
    assert (t["proposals"], t["against"]) == (55, 55)          # not 56


def test_an_unpopular_but_real_request_still_counts(w):
    _meetings(w)
    for who in ("a", "b", "tested"):
        w.vote(f"N{who}", "FOR" if who != "tested" else "AGAINST", cusip="999999AA1",
               name="Small", text="Report on board diversity targets")
    w.vote("Nc", "AGAINST", cusip="999999AA1", name="Small", text="Report on board diversity targets")
    t = w.engine().voting_record("tested", theme="board-diversity")["result"]["overall"]
    assert t["against"] == 56


# ---------------------------------------------------------------- change of mind, company names

@pytest.mark.parametrize("first, then", [
    ("Elect Li Yang as Director", "Elect Li Xiaoguang as Director"),
    ("Fix Number of Directors at 19", "Fix Number of Directors at 15"),
    ("Elect Iwinski as Supervisory Board Member", "Recall Iwinski as Supervisory Board Member"),
    ("Approve Slate Submitted by Shareholders", "Approve Slate Submitted by Shareholders"),
    ("Raise the ownership threshold to 10 percent for meetings",
     "Raise the ownership threshold to 25 percent for meetings")])
def test_different_questions_are_no_change_of_mind(w, first, then):
    w.filing("O")
    w.vote("O", "AGAINST", text=first, day="05/27/2025")
    w.vote("O", "FOR", text=then, day="05/27/2026")
    w.vote("O", "AGAINST", text=ASK, day="05/27/2025")
    w.vote("O", "FOR", text=ASK, day="05/27/2026")
    pairs = w.engine().reversals("m")["result"]["pairs"]
    assert [p["to"]["proposal"] for p in pairs] == [ASK]


def test_a_name_that_fits_several_companies_is_refused_and_spellings_are_not(w):
    w.filing("O")
    for name, cusip in (("The Southern Company", "842587107"), ("SOUTHERN CO", "842587107"),
                        ("Norfolk Southern Corp", "655844108"), ("McDonald’s Corporation", "580135101"),
                        ("Exxon Mobil Corp", "30231G102"), ("Toyota Motor Corp", "892331307"),
                        ("Toyota Industries Corp", "J92628106"), ("Nestl\u00e9 S.A.", "H57312649")):
        w.vote("O", "FOR", name=name, cusip=cusip)
    e = w.engine()

    def found(name):
        return {p["company"] for p in e.company(name)["result"]["proposals"]}
    assert found("Southern") == {"The Southern Company", "SOUTHERN CO"} or \
        e.company("Southern")["result"]["matching"] == 1
    assert "Norfolk Southern Corp" not in found("Southern")
    assert found("McDonalds") == found("mcdonald's") == {"McDonald’s Corporation"}
    assert found("ExxonMobil") == found("30231G102") == {"Exxon Mobil Corp"}
    assert found("nestle") == {"Nestl\u00e9 S.A."}
    for ask in (lambda: e.company("Toyota"), lambda: e.voting_record("m", company="toyota"),
                lambda: e.director_record("m", company="Toyota")):
        with pytest.raises(ValueError, match="2 companies"):
            ask()


def test_a_shortened_list_says_so(w):
    w.filing("O")
    for i in range(5):
        w.vote("O", "FOR", text=f"Item number {'abcde'[i]}x")
    r = w.engine().company("Exxon", limit=2)["result"]
    assert (r["matching"], r["shown"], r["truncated"]) == (5, 2, True)


# ---------------------------------------------------------------- found by the second attack

@pytest.mark.parametrize("title, theme", [
    ("Slate Submitted by Banca Monte Dei Paschi di Siena SpA", ""),
    ("Report on Third-Party Civil Rights Audit", ""),
    ("Report on LGBTQ+ inclusion in human capital management", ""),
    ("Report on Effectiveness of Diversity, Equity and Inclusion Efforts", ""),
    ("Disclose Board Skills and Diversity Matrix", ",board-diversity,"),
    ("Requesting a Board of Directors Skills and Diversity Matrix", ",board-diversity,"),
    ("Report on racial and gender board diversity", ",board-diversity,"),
    ("A proposal entitled \"Board Matrix\" requesting a chart", ",board-diversity,"),
    ("Disclosure of a Board Diversity and Skills Matrix", ",board-diversity,"),
    ("Report to the board on workplace diversity", ""),
    ("Report on human rights policy", ",human-rights,")])
def test_a_theme_holds_what_its_name_says(w, title, theme):
    w.filing("O")
    w.vote("O", "AGAINST", text=title)
    p, = w.engine().proposals("m")["result"]["shown"]
    assert p["themes"] == [t for t in theme.split(",") if t]


def test_emissions_reporting_under_another_method_is_no_counter_report():
    assert not engine.is_rollback("Shareholder proposal requesting alternative emissions reporting")
    assert engine.is_rollback("Alternative Lobbying Report")


def test_a_request_whose_title_says_what_it_asks_counts_however_few_backed_it(w):
    asks = "Approve Business Activities in Line with the Paris Agreement"
    for i, who in enumerate(("a", "b", "c", "d", "tested")):
        w.filing(f"N{who}", inst=who, cik=str(i + 1))
        for n in range(25):
            w.vote(f"N{who}", "FOR", cusip=f"{n:06d}AA1", name=f"Company {n}")
        w.vote(f"N{who}", "AGAINST", cusip="999999AA1", name="Bank", text=asks)
        w.vote(f"N{who}", "AGAINST", cusip="888888AA1", name="Other", text="Audit of climate transition policies")
    t = w.engine().voting_record("tested", theme="climate")["result"]
    assert (t["overall"]["for"], t["overall"]["against"]) == (25, 1)
    assert t["direction_unclear"] == {"items": 1, "for": 0, "against": 1}
    listed = {p["proposal"]: p for p in w.engine().proposals("tested", include_rollback=True)["result"]["shown"]}
    hidden = listed["Audit of climate transition policies"]
    assert hidden["direction_unclear"] and not hidden["asks_to_roll_back_theme"]


def test_one_item_is_left_out_for_all_managers_or_for_none(w):
    """Alphabet 2025: 'AI-driven' was dropped, the misprint 'Al-driven' counted."""
    for i, who in enumerate(("a", "b", "c", "d", "tested")):
        w.filing(f"N{who}", inst=who, cik=str(i + 1))
        for n in range(25):
            w.vote(f"N{who}", "FOR", cusip=f"{n:06d}AA1", name=f"Company {n}")
        word = "Al" if who == "tested" else "AI"
        w.vote(f"N{who}", "AGAINST", cusip="999999AA1", name="Alphabet",
               text=f"Report on {word}-driven climate advertising impact on small customers")
    assert w.engine().voting_record("tested", theme="climate")["result"]["overall"]["against"] == 0


def _registry(**entry):
    return {"m": {"display_name": "M", "npx_ciks": [{"cik": "1", "name": "Trust", **entry}]}}


def _built(w, registry):
    w.c.commit()
    engine.build(w.folder / "l.db", w.folder / "e.db", registry)
    return engine.Engine(w.folder / "e.db", w.folder / "l.db")


def test_other_firms_funds_in_a_shared_trust_are_not_the_managers_record(w):
    w.filing("O")
    w.vote("O", "FOR", fund="S000000001")
    w.vote("O", "AGAINST", fund="S000000002", cusip="22222AAA2", name="Other")
    rules = {"series_adviser": {"S000000001": [{"key": "M", "from": "2020-01-01"}]}}
    e = _built(w, _registry(**rules, shared_trust=True))
    t = e.voting_record("m")["result"]["overall"]
    assert (t["for"], t["against"]) == (1, 0)
    assert e.db.execute("SELECT value FROM meta WHERE key='shared_trust_lines_left_out'").fetchone()[0] == "1"
    rows = release.votes_rows(w.c, ["accession", "vote_series"], "", *release.adviser_context(
        w.c, _registry(**rules, shared_trust=True)))
    assert sorted((r[1], r[-2]) for r in rows()) == [("S000000001", "m"), ("S000000002", None)]
    t = _built(w, _registry(**rules)).voting_record("m")["result"]["overall"]
    assert (t["for"], t["against"]) == (1, 1)              # an ordinary trust: kept, with a warning


def test_votes_cast_only_by_outside_managers_say_so(w):
    w.filing("O")
    w.vote("O", "AGAINST")
    e = _built(w, _registry(adviser_key_history=[{"key": "EXTERNAL", "from": "2020-01-01"}]))
    r = e.voting_record("m")
    assert e.db.execute("SELECT adviser FROM proposals").fetchone()[0] == "EXTERNAL"
    assert any("EXTERNAL" in c for c in r["caveats"])


def _record_dates(w, meetings=6):
    for i, who in enumerate(("a", "b", "c", "d")):
        w.filing(f"N{who}", inst=who, cik=str(i + 1))
        for n in range(meetings):
            w.vote(f"N{who}", "FOR", cusip=f"{n:06d}AA1", name=f"Company {n}",
                   day="05/27/2026" if who != "d" else "03/29/2026")


def test_a_filing_that_gives_record_dates_as_meeting_dates_is_noticed(w):
    _record_dates(w)
    e = w.engine()
    assert e.db.execute("SELECT value FROM meta WHERE key='shifted_filings'").fetchone()[0] == "Nd"


MIXED_UP = ("Ratification of Appointment of Deloitte & Touche LLP", "Elect Director Mary Roe",
            "Advisory Vote to Ratify Named Executive Officers' Compensation")


def _labels(w, acc, wrong, right):
    w.filing(acc)
    for n in range(wrong + right):
        w.vote(acc, "FOR", MIXED_UP[n % 3] if n < wrong else ASK, cusip=f"{n:06d}AA1", name=f"Co {n}")
    w.c.execute("UPDATE votes SET isin='US0378331005'")


def _named(w):
    return w.engine().db.execute("SELECT value FROM meta WHERE key='mislabelled_filings'").fetchone()[0]


def test_a_filing_that_calls_managements_items_shareholder_proposals_is_named(w):
    _labels(w, "N", 15, 10)
    assert _named(w) == "N"


def test_contested_nominees_are_no_mix_up(w):
    _labels(w, "N", 0, 5)
    for n in range(40):
        w.vote("N", "FOR", f"Elect Director Number{n} Roe")
    w.c.execute("UPDATE votes SET isin='US0378331005'")
    assert _named(w) == ""


def test_the_labels_of_a_known_mixed_up_filing_make_no_shareholder_decision(w):
    """JPMorgan's second amendment of 2026 made auditors and pay 255 votes for shareholder
    proposals: support at US companies seemed to double."""
    _labels(w, "0001193125-26-375638", 15, 10)
    e = w.engine()
    assert e.db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    assert e.db.execute("SELECT value FROM meta WHERE key='mislabelled_filings'").fetchone()[0] == ""


def test_a_blank_sponsor_is_read_from_a_title_that_says_it(w):
    """Global X left the sponsor out of its reports of 2024 and 2025: its shareholder proposals
    were missing, and it seemed to have voted on none."""
    w.filing("N")
    w.vote("N", "AGAINST", "A shareholder proposal regarding report on climate transition plan")
    w.vote("N", "AGAINST", "Stockholder Proposal - Report on Climate Lobbying", cusip="123456AA1")
    w.vote("N", "FOR", "Approve amendment of the shareholder proposal deadline", cusip="223456AA1")
    w.vote("N", "FOR", "Climate Action Plan", cusip="323456AA1")
    w.c.execute("UPDATE votes SET vote_source=''")
    e = w.engine()
    assert e.db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 2
    w.c.execute("UPDATE votes SET vote_source='ISSUER'")
    assert w.engine().db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0


def _seats(w, acc, inst, *titles, source="ISSUER"):
    w.filing(acc, inst=inst, cik=str(sum(map(ord, inst))))
    for t in titles:
        w.vote(acc, "FOR", t)
    w.c.execute("UPDATE votes SET vote_source=?, category_type='DIRECTOR ELECTIONS', isin='US0378331005' "
                "WHERE accession=?", (source, acc))


def _directors(w):
    return w.engine().db.execute("SELECT COUNT(*) FROM director_votes").fetchone()[0]


def test_a_rivals_candidates_are_never_managements_nominees(w):
    """Walt Disney, 2024-04-03: the candidates of Trian stood as management's nominees."""
    _seats(w, "A", "a", "Elect Mary Roe", "Elect John Doe")
    assert _directors(w) == 2
    _seats(w, "B", "b", "TRIAN NOMINEE OPPOSED BY THE COMPANY: John Doe")
    assert _directors(w) == 0


def test_seats_that_two_managers_file_as_a_shareholders_item_are_contested(w):
    _seats(w, "A", "a", "Elect Mary Roe", "Elect John Doe")
    _seats(w, "B", "b", "Elect John Doe", source="SECURITY HOLDER")
    assert _directors(w) == 2                         # one filer alone can be mistaken
    _seats(w, "C", "c", "Elect John Doe", source="SECURITY HOLDER")
    assert _directors(w) == 0


def test_a_proposal_about_elections_makes_no_contest(w):
    _seats(w, "A", "a", "Elect Mary Roe")
    for i in "BC":
        _seats(w, i, i.lower(), "Shareholder proposal: elect each director annually",
               "Request for Cumulative Voting for Board Elections", source="SECURITY HOLDER")
    assert _directors(w) == 1


def test_two_real_meetings_of_a_few_companies_are_no_shift(w):
    _record_dates(w, 2)
    assert w.engine().db.execute("SELECT value FROM meta WHERE key='shifted_filings'").fetchone()[0] == ""


def test_a_known_unusable_filing_is_never_counted(w, monkeypatch):
    _record_dates(w)
    monkeypatch.setattr(ledger, "UNUSABLE_FILINGS", {"Nd": "gives the record date"})
    assert "Nd" not in {v[0] for v in w.counted()}
    assert w.c.execute("SELECT COUNT(*) FROM votes WHERE accession='Nd'").fetchone()[0] == 6     # kept


def test_one_wrong_code_does_not_join_two_companies(w):
    w.filing("O")
    w.filing("P", inst="n", cik="2")
    for n in range(8):
        w.vote("O", "AGAINST", name="Swatch Group AG", cusip="H83949141", text=f"Question {n} on pay")
        w.vote("O", "FOR", name="Linde plc", cusip="G54950103", text=f"Question {n} on pay")
    w.vote("P", "FOR", name="LINDE PLC", cusip="H83949141")
    for n in range(4):
        w.vote("P", "FOR", name="Facebook Inc", cusip="30303M102", text=f"Question {n} on pay")
    w.vote("P", "FOR", name="Meta Platforms Inc", cusip="30303M102", day="05/27/2025")
    e = w.engine()
    r = e.voting_record("m", company="Linde")["result"]["overall"]
    assert (r["for"], r["against"]) == (8, 0)
    assert e.company("Meta Platforms")["result"]["matching"] == 5           # a renamed firm stays one


def test_an_unreadable_date_is_in_no_period(w):
    w.filing("O")
    w.vote("O", "FOR", day="00/22/2024")
    w.vote("O", "FOR", day="05/27/2021", cusip="22222AAA2")
    e = w.engine()
    assert e.voting_record("m", until="2022-01-01")["result"]["overall"]["proposals"] == 1
    assert e.voting_record("m", since="2020-01-01")["result"]["overall"]["proposals"] == 1


def test_a_merger_payment_vote_is_no_annual_say_on_pay(w):
    w.filing("O")
    for text, how in (("Advisory Vote to Ratify Named Executive Officers' Compensation", "FOR"),
                      ("Advisory Vote on Golden Parachutes", "AGAINST"),
                      ("Approve merger-related compensation", "AGAINST")):
        w.c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description, "
                    "how_voted, shares_voted, vote_source, category_type) VALUES ('O','X','30231G102',"
                    "'05/27/2026',?,?,9,'ISSUER','SECTION 14A SAY-ON-PAY VOTES')", (text, how))
    r = w.engine().pay_record("m")["result"]
    assert r["overall"]["opposed"] == 0 and r["merger_items"] == 2


def test_a_title_without_a_subject_is_no_change_of_mind(w):
    w.filing("O")
    for text in ("Amend Articles of Association", "Approve Changes in the Boards of the Company",
                 "Shareholder Proposal 1", ASK):
        w.vote("O", "AGAINST", text=text, day="05/27/2025")
        w.vote("O", "FOR", text=text, day="05/27/2026")
    pairs = w.engine().reversals("m")["result"]["pairs"]
    assert [p["to"]["proposal"] for p in pairs] == [ASK]


def test_the_duplicate_check_never_reads_all_votes_for_one_filing(w):
    """It read all 103 million lines once per filer and period: on the real ledger it would have
    run for months, and with it the correction the owner is asked to run."""
    for i, form in enumerate(("N-PX", "N-PX/A")):
        w.filing(f"F{i}", form=form, day=f"2026-08-0{i + 1}")
        w.vote(f"F{i}", "FOR")
    seen = []
    w.c.set_trace_callback(seen.append)
    ledger.dedupe_votes(w.c)
    w.c.set_trace_callback(None)
    asked = [q for q in seen if "votes" in q and "MAX(id)" not in q and q.split()[0] in ("SELECT", "INSERT")]
    assert len(asked) >= 4
    for q in asked:
        plan = [r[3] for r in w.c.execute("EXPLAIN QUERY PLAN " + q)]
        assert not [step for step in plan if step.startswith(("SCAN v", "SCAN votes"))], q


def test_the_coverage_list_leaves_out_other_firms_funds_and_undated_lines(w):
    """The draft of 2026-12-29 listed 275,790 votes for GQG; its votes file held 18,615. And one
    undated line of another firm's fund emptied the whole date range."""
    w.filing("O")
    w.vote("O", "FOR", fund="S000000001")
    w.vote("O", "FOR", fund="S000000001", day="", cusip="33333AAA3")
    w.vote("O", "FOR", fund="S000000001", day="30/07/2099", cusip="44444AAA4")
    w.vote("O", "AGAINST", fund="S000000002", cusip="22222AAA2", name="Other")
    w.filing("P")                                # holds nothing but another firm's fund
    w.vote("P", "AGAINST", fund=None, cusip="22222AAA2", name="Other")
    reg = _registry(series_adviser={"S000000001": [{"key": "M", "from": "2020-01-01"}]}, shared_trust=True)
    shared = engine.shared_trusts(reg)
    row = dataset.coverage(w.c, shared)[0]
    assert (row["votes"], row["npx_filings"]) == (3, 1)
    assert row["votes_by_kind"] == {"shareholder_proposals": 3}
    assert row["vote_dates"] == "2026-05-27 → 2026-05-27"
    assert "| 3 | 2026-05-27 → 2026-05-27 |" in (sheet := dataset.build_datasheet(w.c, shared))
    assert "2 vote lines belong to funds of other firms" in sheet


def test_a_release_whose_coverage_list_disagrees_with_its_votes_is_refused():
    rows = [{"institution_id": "m", "votes": 4}, {"institution_id": "n", "votes": 0}]
    release.check_coverage(rows, {"m": 4, None: 7})
    with pytest.raises(release.UnfitDataError, match="m: 4 listed, 3 in the file"):
        release.check_coverage(rows, {"m": 3, None: 7})
    with pytest.raises(release.UnfitDataError, match="x: 0 listed, 1 in the file"):
        release.check_coverage(rows, {"m": 4, "x": 1})


SEATS = (
    "The election to the Board of Directors of Barnwell of James C. Cornell, Ned L. Sherwood and Gregory W. "
    "Sullivan, to serve until the 2026 annual meeting: Ned L. Sherwood",
    "Slate 2 Submitted by Institutional Investors (Assogestioni)",
    "Election of 13 directors for a term to end as of the 2025 annual meeting of shareholders: Betsy Atkins",
    "The Boots Capital nominees OPPOSED by the Company: Charles Campbell Green III",
    "SOC Group nominee OPPOSED by Starbucks: Maria Echaveste",
    "AREX NOMINEES OPPOSED BY ENHABIT: Dr. Gregory S. Sheff",
    "Elliott's proposal to elect Brian S. Coffman and Michael A. Heim as Class I Directors",
    "The Board Removal Proposal: To remove each director of the Company, including Juan Carlos Dalto",
    "THAT Peter Allen be removed from office as a director of the Company with immediate effect.",
    "Percentage of Votes to Be Assigned - Elect Thales Kroth de Souza as Independent Director",
    "Election of six directors to serve until their earlier death, resignation or removal: Jane Roe",
    "TRIAN RECOMMENDED NOMINEE: James (Jay) A. Rasulo",
)
NO_SEATS = (
    "To elect each director annually.", "Proposal to Elect Each Director Annually",
    "Shareholder proposal to elect each director annually.", "Remove Emissions Reduction Targets.",
    "Stockholder proposal to adopt cumulative voting for the election of directors",
    "Shareholder proposal regarding voting standard for election of directors.",
    "Require a Majority Vote for the Election of Directors",
    "Stockholder proposal to require election of directors by a majority of votes cast",
    "Shareholder proposal regarding fair treatment of shareholder nominees",
    "Advisory vote on shareholder proposal to permit shareholder removal of directors without cause.",
    "Stockholder proposal to remove the one-year holding period requirement to call a special meeting.",
    "Shareholder Proposal - Inclusion of Non-Management Employees on Director Nominee Candidate Lists.",
    "Request that the Company reform the election of its directors to list more candidates than seats",
    'Stockholder proposal entitled "Remove DEI from Board Candidate Considerations."',
    "Reimbursement of expenses for shareholder nominees", "Adopt a rule for the election of directors",
    "Report on board diversity of director nominees", "Report on Lobbying")


def test_a_seat_on_the_board_is_told_from_a_proposal_about_elections():
    assert [t for t in SEATS if not engine.is_seat(t)] == []
    assert [t for t in NO_SEATS if engine.is_seat(t)] == []


def test_a_board_seat_at_a_us_company_is_no_shareholder_proposal(w):
    """6,426 seats of proxy fights raised State Street's support from 17.8% to 22.0% (2026-12-30)."""
    _seats(w, "A", "a", *SEATS[:3], "Report on Lobbying", source="SECURITY HOLDER")
    rows = w.engine().db.execute("SELECT description FROM proposals").fetchall()
    assert [r[0] for r in rows] == ["Report on Lobbying"]


def test_a_director_vote_without_a_named_proposer_counts(w):
    """About 7,700 director rows: the filer left the field for the proposer empty."""
    _seats(w, "A", "a", "Elect Mary Roe", source="")
    assert _directors(w) == 1


def test_a_nominee_opposed_by_a_company_by_name_is_a_rival(w):
    """Starbucks, 2024-03-13: three rivals stood as management's nominees, with 36 AGAINST."""
    _seats(w, "A", "a", "Elect Mary Roe")
    _seats(w, "B", "b", "SOC Group nominee OPPOSED by Starbucks: Maria Echaveste")
    assert _directors(w) == 0


def test_a_contest_is_seen_where_a_filer_gives_no_company_code(w):
    _seats(w, "A", "a", "Elect Mary Roe")
    _seats(w, "B", "b", "Dissident nominee: John Doe")
    _seats(w, "C", "c", "Elect Mary Roe")
    w.c.execute("UPDATE votes SET cusip='' WHERE accession='C'")
    assert _directors(w) == 0


def test_a_request_for_yearly_elections_makes_no_contest(w):
    """Agilent, 2025-03-13: 134 votes on management's nominees of 45 managers were left out."""
    _seats(w, "A", "a", "Elect Mary Roe")
    for i in "BC":
        _seats(w, i, i.lower(), "To elect each director annually.", source="SECURITY HOLDER")
    assert _directors(w) == 1


def test_a_sliver_on_the_other_sides_card_is_no_second_decision(w):
    """Norfolk Southern, 2024-05-09: State Street stood FOR and AGAINST one lobbying report; the FOR
    was 590 of 1.5 million shares, filed under the wording of the rival's card."""
    w.filing("N")
    for text in ("Report on lobbying", "Report on climate", "Report on pay"):
        w.vote("N", "AGAINST", text, shares=10_000)
    w.vote("N", "FOR", "A shareholder proposal regarding an annual report on lobbying", shares=400)
    e = w.engine().db
    assert e.execute("SELECT DISTINCT position FROM proposals").fetchall()[0][0] == "AGAINST"
    assert e.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 3
    assert e.execute("SELECT value FROM meta WHERE key='slivers_left_out'").fetchone()[0] == "1"


def test_one_mistyped_share_count_hides_no_other_vote(w):
    w.filing("N")
    for text, n in (("Report on lobbying", 100), ("Report on climate", 100), ("Report on pay", 10**9)):
        w.vote("N", "AGAINST", text, shares=n)
    assert w.engine().db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 3


def test_a_seat_without_an_isin_is_no_proposal_either(w):
    """980 rows at 45 meetings (Walt Disney, Norfolk Southern): some filers give no ISIN."""
    _seats(w, "A", "a", "Elect Mary Roe")
    _seats(w, "B", "b", "Election of 13 directors: Betsy Atkins", "Report on Lobbying", source="SECURITY HOLDER")
    _seats(w, "C", "c", "Election of 13 directors: Betsy Atkins", source="SECURITY HOLDER")
    w.c.execute("UPDATE votes SET isin=NULL WHERE accession IN ('B','C')")
    e = w.engine().db
    assert [r[0] for r in e.execute("SELECT description FROM proposals")] == ["Report on Lobbying"]
    assert e.execute("SELECT COUNT(*) FROM director_votes").fetchone()[0] == 0          # and it was a contest


def test_a_seat_at_a_foreign_company_stays_where_the_filer_put_it(w):
    _seats(w, "A", "a", "Elect Yang Yan as Director", source="SECURITY HOLDER")
    w.c.execute("UPDATE votes SET isin='CNE000001HR3', cusip='Y9866G101'")
    assert w.engine().db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1


@pytest.mark.parametrize("title", [
    "COMPANY NOMINEE OPPOSED BY H PARTNERS: Jochen Zeitz",
    "COMPANY NOMINEES OPPOSED BY THE BIGLARI GROUP To elect ten (10) directors: Gilbert Davila",
    "Election of Directors: David Goebel (Company nominee opposed by Biglari)"])
def test_a_shareholder_against_the_companys_own_nominee_makes_no_contest(w, title):
    """Harley-Davidson, Cracker Barrel, Jack in the Box: 1,789 real votes were left out."""
    _seats(w, "A", "a", "Elect Mary Roe", title)
    assert _directors(w) == 2


def test_a_rival_named_beside_the_company_nominees_is_still_a_rival(w):
    _seats(w, "A", "a", "Elect Mary Roe",
           "Company nominees: Stilwell nominees OPPOSED by the Company: Joseph D. Stilwell")
    assert _directors(w) == 0


def _pay(w, acc, *items):
    w.filing(acc)
    for text, how, shares, source in items:
        w.vote(acc, how, text, shares=shares)
        w.c.execute("UPDATE votes SET vote_source=?, category_type='SECTION 14A SAY-ON-PAY VOTES' "
                    "WHERE id=(SELECT MAX(id) FROM votes)", (source,))


def test_a_shareholder_proposal_is_no_vote_on_managements_pay(w):
    """Meta, 2026-05-27: FOR a yearly vote on pay read as approval of the pay."""
    _pay(w, "A", ("A shareholder proposal regarding annual vote regarding executive pay", "FOR", 9, "SECURITY HOLDER"),
         ("Advisory vote on executive compensation", "FOR", 9, "ISSUER"))
    assert [r[0] for r in w.engine().db.execute("SELECT description FROM pay_votes")] == [
        "Advisory vote on executive compensation"]


@pytest.mark.parametrize("text", [
    "To approve the compensation payments that will or may be paid to named executive officers in connection with the transactions",
    "compensatory arrangements between Avadel and its named executive officers relating to the Transaction",
    "certain compensation arrangements for named executive officers in connection with the Proposed Transactions",
    "compensation of its named executive officers in connection with the Sale"])
def test_pay_for_selling_the_company_is_no_yearly_pay(w, text):
    _pay(w, "A", (text, "AGAINST", 9, "ISSUER"))
    assert w.engine().db.execute("SELECT kind FROM pay_votes").fetchone()[0] == "merger"


def test_how_often_to_vote_on_pay_is_a_cast_vote(w):
    """State Street at Apollo, 2026-06-08: 1,265,818 shares for ONE YEAR and 2,214 abstaining."""
    _pay(w, "A", ("Frequency of the vote on pay", "ONE YEAR", 10_000, "ISSUER"),
         ("Frequency of the vote on pay", "ABSTAIN", 20, "ISSUER"),
         ("Advisory vote on executive compensation", "FOR", 10_000, "ISSUER"),
         ("Ratify the second plan of compensation", "FOR", 10_000, "ISSUER"),
         ("Advisory vote on compensation, blue card", "AGAINST", 20, "ISSUER"))
    got = {r[0] for r in w.engine().db.execute("SELECT description FROM pay_votes")}
    assert len(got) == 3 and "Advisory vote on compensation, blue card" not in got


def test_slivers_leave_the_directors_but_never_a_pool_of_unknown_voters(w):
    w.filing("N")
    for text, n in (("Elect A", 9000), ("Elect B", 9000), ("Elect A, blue card", 9)):
        w.vote("N", "FOR", text, shares=n)
    w.c.execute("UPDATE votes SET vote_source='ISSUER', category_type='DIRECTOR ELECTIONS'")
    assert _directors(w) == 2
    w.c.commit()
    engine.build(w.folder / "l.db", w.folder / "e.db",
                 {"m": {"npx_ciks": [{"cik": "1", "adviser_key": "UNRESOLVED", "adviser_source": "https://x"}]}})
    n = engine.sqlite3.connect(w.folder / "e.db").execute("SELECT COUNT(*) FROM director_votes").fetchone()[0]
    assert n == 3


def test_two_companies_with_a_like_name_are_not_one_contest(w):
    _seats(w, "A", "a", "Elect Mary Roe")
    w.c.execute("UPDATE votes SET issuer_name='First Financial Bankshares', cusip='32020R109'")
    _seats(w, "B", "b", "Dissident nominee: John Doe")
    w.c.execute("UPDATE votes SET issuer_name='First Horizon Corporation' WHERE accession='B'")
    assert _directors(w) == 1


def test_the_lines_behind_a_decision_are_of_one_company_only(w):
    """Without a company code KGHM's votes stood behind a decision at PKO Bank Polski."""
    w.filing("A")
    for name in ("PKO Bank Polski", "KGHM Polska Miedz"):
        w.vote("A", "FOR", "Elect a member", cusip="", name=name)
    e = w.engine()
    pid = e.db.execute("SELECT proposal_id FROM proposals WHERE issuer_name LIKE 'PKO%'").fetchone()[0]
    assert len(e.fund_votes(pid)["result"]["lines"]) == 1


def test_a_foreign_company_with_shares_in_new_york_has_no_us_contest(w):
    """Vale, Petrobras, AXA: minority holders fill seats there every year, no rivals stood."""
    seat = "Elect Aristoteles Nogueira Filho as Director Appointed by Minority Shareholder"
    for acc in ("A", "B"):
        _seats(w, acc, acc.lower(), "Elect Mary Roe", "Elect Jane Doe")
        _seats(w, acc + "2", acc.lower(), seat, "Elect Ann Lee", source="SECURITY HOLDER")
        _seats(w, acc + "3", acc.lower(), "Elect Mary Roe", "Elect Jane Doe")     # half of all lines, as at Petrobras
    w.c.execute("UPDATE votes SET issuer_name='Vale SA', isin='BRVALEACNOR0', cusip='P9661Q155'")
    w.c.execute("UPDATE votes SET isin='US91912E1055', cusip='91912E105' WHERE LENGTH(accession)=2")
    assert _directors(w) == 8
