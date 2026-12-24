"""What an independent attacker got past the vote counting on 2026-12-24, kept as tests."""

from types import SimpleNamespace

import pytest

from glasshouse import engine, http, ledger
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

def _meetings(w, hidden="Shareholder Proposal Regarding Civil Rights Audit"):
    """Four usual supporters and one firm under test. 25 clear requests, then one item whose
    title sounds friendly although no supporter backed it."""
    for i, who in enumerate(("a", "b", "c", "d", "tested")):
        w.filing(f"N{who}", inst=who, cik=str(i + 1))
        for n in range(55):
            w.vote(f"N{who}", "FOR" if who != "tested" else "AGAINST", cusip=f"{n:06d}AA1",
                   name=f"Company {n}", text="Report on board diversity")
        w.vote(f"N{who}", "AGAINST", cusip="911312106", name="UPS", text=hidden)


@pytest.mark.parametrize("hidden", [
    "Shareholder Proposal Regarding Civil Rights Audit", "Report on Diversity Report Assumptions"])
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


def test_a_title_both_sides_use_counts_only_when_supporters_agreed(w):
    w.filing("Nx", inst="x")
    w.vote("Nx", "AGAINST", text="Civil Rights Audit")
    w.vote("Nx", "AGAINST", text="Racial Equity and Civil Rights Audit", cusip="22222AAA2")
    t = w.engine().voting_record("x", theme="board-diversity")["result"]["overall"]
    assert t["against"] == 1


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
