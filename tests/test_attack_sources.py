"""What an attacker, a bad download or a full disk did to the penalty lists, the policy
archive, the backup and the alarms in the audit of 2026-12, and what must keep working."""

import hashlib
import io
import os
import sqlite3
import subprocess
import threading
import zipfile
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from glasshouse import cli, doctor, http, ledger, publish
from glasshouse.ingest import commitments as cm
from glasshouse.ingest import epa_echo, fed
from glasshouse.ingest import sai_appendix as sai


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "COMMITMENTS_DIR", tmp_path / "commitments")
    c = ledger.connect(tmp_path / "l.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('m','M')")
    c.commit()
    return c


def _published(conn, tmp_path):
    q = sqlite3.connect(publish.build_public_snapshot(conn, tmp_path / "p.db"))
    return q.execute("SELECT company_name, description, source_url FROM enforcement_actions "
                     "ORDER BY 1, 2").fetchall()


# ---------------------------------------------------------------- Federal Reserve
HEAD = ("Effective Date,Termination Date,Individual,Individual Affiliation,Banking Organization,"
        "Action,URL,Note\n")


def _fed(monkeypatch, body, head=HEAD):
    monkeypatch.setattr(fed.http, "get", lambda *a, **k: SimpleNamespace(
        content=(head + body).encode()))
    return fed.fetch()


def test_a_person_in_the_bank_column_is_not_recorded(monkeypatch):
    got = _fed(monkeypatch, '01/02/2020,,,First Bank,"Smith, John A.",Prohibition,/x.htm,\n'
                            '01/02/2020,,,,Jane Q. Doe,Civil Money Penalty,/x.htm,\n'
                            '01/02/2020,,,,"Higher One, Incorporated, New Haven",Order,/x.htm,\n'
                            '01/02/2020,,,,"MORGAN STANLEY, New York, New York",Order,/x.htm,\n'
                            '01/02/2020,,,,"JPMorgan Chase & Co., New York",Order,/x.htm,\n')
    assert [a.company_name for a in got] == ["Higher One, Incorporated, New Haven",
                                             "MORGAN STANLEY, New York, New York",
                                             "JPMorgan Chase & Co., New York"]


def test_the_lists_asides_about_people_are_not_repeated(monkeypatch):
    a, = _fed(monkeypatch, '01/02/2020,,,,First Bank,"Civil Money Penalty $2,000 (collectively with '
                           'Edwin L. Example)",/x.htm,See also John Smith\n')
    assert a.description == "Civil Money Penalty $2,000. The sum was assessed on several parties together."


@pytest.mark.parametrize("column", ["Termination Date", "Action", "Effective Date", "URL", "Individual"])
def test_a_renamed_column_stops_the_whole_list(monkeypatch, column):
    with pytest.raises(ValueError, match="changed its columns"):
        _fed(monkeypatch, "01/02/2020,,,,First Bank,Order,/x.htm,\n", HEAD.replace(column, "Other", 1))


def test_an_ended_order_always_says_so(monkeypatch):
    a, = _fed(monkeypatch, "01/02/2020,05/05/2021,,,First Bank,Order,/c.htm," + "n" * 600 + "\n")
    assert a.description.startswith("Terminated 2021-05-05")
    with pytest.raises(ValueError, match="termination date"):
        _fed(monkeypatch, "01/02/2020,sometime,,,First Bank,Order,/c.htm,\n")


def test_two_orders_of_one_day_stay_two_and_a_repeated_row_stays_one(monkeypatch):
    got = _fed(monkeypatch, "01/02/2020,,,,First Bank,Order,/case1.htm,\n"
                            "01/02/2020,,,,First Bank,Order,/case2.htm,\n"
                            "01/02/2020,,,,First Bank,Order,/case2.htm,\n")
    assert len({a.primary_ref for a in got}) == len(got) == 2


def test_a_list_cut_off_in_a_row_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="cut off"):
        _fed(monkeypatch, "01/02/2020,,,,First Bank,Order,/c.htm,\n01/02/2020,,,,Sec")


@pytest.mark.parametrize("url", ["https://", "http://localhost/x.htm", "https://evil.example/x.htm",
                                 "N/A", "DNE", "javascript:alert(1)", "//evil.example/x.htm"])
def test_a_link_that_leads_elsewhere_becomes_the_list_itself(monkeypatch, url):
    a, = _fed(monkeypatch, f"01/02/2020,,,,First Bank,Order,{url},\n")
    assert a.source_url == fed.PUBLIC_URL


@pytest.mark.parametrize("url", ["/newsevents/a1.htm", "https://www.federalreserve.gov/newsevents/a1.htm"])
def test_the_banks_own_case_page_is_linked(monkeypatch, url):
    a, = _fed(monkeypatch, f"01/02/2020,,,,First Bank,Order,{url},\n")
    assert a.source_url == "https://www.federalreserve.gov/newsevents/a1.htm"


def _run_fed(conn, monkeypatch, body):
    monkeypatch.setattr(fed.http, "get", lambda *a, **k: SimpleNamespace(content=(HEAD + body).encode()))
    monkeypatch.setattr(cli, "_conn", lambda create=False: conn)
    cli.cmd_ingest_enforcement(SimpleNamespace(source="fed"))


def test_a_shortened_list_takes_nothing_back_but_a_real_withdrawal_does(conn, monkeypatch, tmp_path):
    rows = [f"01/02/2020,,,,Bank {i:02},Order,/x{i}.htm,\n" for i in range(20)]
    _run_fed(conn, monkeypatch, "".join(rows))
    with pytest.raises(ValueError, match="20 are on file"):
        _run_fed(conn, monkeypatch, "".join(rows[:10]))
    assert len(_published(conn, tmp_path)) == 20
    assert conn.execute("SELECT ok FROM ingest_runs ORDER BY id DESC").fetchone()[0] == 0
    _run_fed(conn, monkeypatch, "".join(rows[:19]))          # the same day, one row withdrawn
    assert [r[0] for r in _published(conn, tmp_path)] == [f"Bank {i:02}" for i in range(19)]


# ---------------------------------------------------------------- EPA
def _zip(defendants, cases):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("CASE_DEFENDANTS.csv",
                   "ACTIVITY_ID,DEFENDANT_NAME,NAMED_IN_SETTLEMENT_FLAG\n" + defendants)
        z.writestr("CASE_ENFORCEMENTS.csv",
                   "ACTIVITY_ID,ACTIVITY_TYPE_DESC,TOTAL_PENALTY_ASSESSED_AMT,CASE_STATUS_DATE,"
                   "CASE_NUMBER,CASE_NAME,ENF_SUMMARY_TEXT,ACTIVITY_STATUS_DESC,ENF_OUTCOME_DESC\n" + cases)
    return out.getvalue()


def _epa(monkeypatch, tmp_path, body):
    monkeypatch.setattr(epa_echo, "CACHE", tmp_path / "echo" / "case.zip")
    asked = []

    def get(url, **kw):
        asked.append(url)
        return SimpleNamespace(content=body, iter_content=lambda n: [body], headers={},
                               raise_for_status=lambda: None, __enter__=None)
    monkeypatch.setattr(epa_echo, "get", get, raising=False)

    def download(url, dest, **kw):
        asked.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        return dest
    monkeypatch.setattr(epa_echo, "download", download, raising=False)
    return epa_echo.fetch(), asked


CASE = "{},Judicial,50000,01/02/2020,C-{},US v John Smith,,{},Final Order With Penalty\n"


def test_epas_file_is_fetched_again_every_time(monkeypatch, tmp_path):
    good = _zip("1,CHEVRON CORPORATION,Y\n", CASE.format(1, 1, "Closed"))
    assert len(_epa(monkeypatch, tmp_path, good)[0]) == 1
    actions, asked = _epa(monkeypatch, tmp_path, _zip("", ""))
    assert asked and actions == []                          # EPA withdrew the case
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        _epa(monkeypatch, tmp_path, good[:200])
    assert len(_epa(monkeypatch, tmp_path, good)[0]) == 1     # a cut file is not kept


def test_epa_people_open_cases_and_double_spellings_are_not_recorded(monkeypatch, tmp_path):
    names = ['"HESS, J."', "HESS", "A. HESS", "CHEVRON CORPORATION", "Phillips 66 Co", "HESS CORP"]
    z = _zip("".join(f"{i},{n},Y\n" for i, n in enumerate(names, 1)) + "4,Chevron Corp.,Y\n",
             "".join(CASE.format(i, i, "Closed") for i in range(1, 6))
             + CASE.format(6, 6, "Complaint Filed"))
    got, _ = _epa(monkeypatch, tmp_path, z)
    assert sorted(a.company_name for a in got) == ["CHEVRON CORPORATION", "Phillips 66 Co"]
    assert not any("Smith" in a.description for a in got)


# ---------------------------------------------------------------- the policy archive
WORDS = ["directors", "board", "remuneration", "climate", "shareholder", "proposals", "companies", "governance", "independence", "committee", "chair", "audit", "compensation", "disclosure", "lobbying", "rights", "capital", "allocation", "mergers", "dividends", "auditors", "political", "spending", "emissions", "targets", "oversight", "accountability"]
POLICY = ("<html><title>Policy</title><body>"
          + " ".join(f"We {w} vote on {w} matters {i}." for i, w in enumerate(WORDS * 3)) + "</body></html>")
DOC = {"label": "p", "url": "https://m.example/policy"}


def _capture(conn, monkeypatch, body, ctype="text/html", doc=DOC, day="2026-12-02"):
    class Day(date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(day)
    monkeypatch.setattr(cm, "date", Day)

    class Now(datetime):                             # the log of sightings speaks of the same day
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(f"{day}T12:00:00")
    monkeypatch.setattr(cm, "datetime", Now)
    raw = body if isinstance(body, bytes) else body.encode()
    monkeypatch.setattr(cm.http, "get", lambda *a, **k: SimpleNamespace(
        content=raw, headers={"Content-Type": ctype}))
    before = conn.execute("SELECT COUNT(*) FROM commitments WHERE superseded=0").fetchone()[0]
    cm.fetch_live(conn, {"m": {"commitments": [doc]}})
    return conn.execute("SELECT COUNT(*) FROM commitments WHERE superseded=0").fetchone()[0] - before


LOGIN = "<html><title>Sign in</title><body>" + "Please sign in to continue. Email Password. " * 20
NOT_A_POLICY = [
    (LOGIN, "text/html"), (b"", "text/html"), ('{"error":"rate limited"}', "application/json"),
    ("<html><title>We value your privacy</title>" + "Accept all cookies to continue. " * 20, "text/html"),
    ("<html><body>" + "議決権行使の方針について説明します。" * 60, "text/html"),
    ("<html><body><img src=x> 503 503", "text/html"), ("<html><body>Zurzeit nicht verfügbar", "text/html"),
    (b"%PDF-1.4\ngarbage\n%%EOF", "application/pdf"), ("Internal Server Error", "text/plain")]


@pytest.mark.parametrize("body,ctype", NOT_A_POLICY)
@pytest.mark.parametrize("first", [True, False])
def test_what_is_not_a_policy_is_held_back(conn, monkeypatch, body, ctype, first):
    if not first:
        assert _capture(conn, monkeypatch, POLICY, day="2026-12-01") == 1
    assert _capture(conn, monkeypatch, body, ctype) == 0
    assert _capture(conn, monkeypatch, POLICY, day="2026-12-03") == int(first)   # the real one still counts


def test_a_page_cut_in_the_middle_or_a_login_under_the_menu_is_held_back(conn, monkeypatch):
    _capture(conn, monkeypatch, POLICY, day="2026-12-01")
    assert _capture(conn, monkeypatch, POLICY[:int(len(POLICY) * .4)]) == 0
    assert _capture(conn, monkeypatch, "<html><body>vote voting proxy stewardship engagement "
                    + " ".join(WORDS) + " Please sign in") == 0


def test_real_changes_are_recorded(conn, monkeypatch):
    _capture(conn, monkeypatch, POLICY, day="2026-12-01")
    assert _capture(conn, monkeypatch, POLICY.replace("vote on climate", "no longer vote on climate")) == 1
    half = POLICY[:int(len(POLICY) * .7)] + "</body></html>"
    assert _capture(conn, monkeypatch, half, day="2026-12-03") == 1


def test_a_person_can_accept_a_page_that_was_held_back(conn, monkeypatch):
    _capture(conn, monkeypatch, POLICY, day="2026-12-01")
    short = "<html><body>We vote. We vote by proxy. We engage. We vote again."
    assert _capture(conn, monkeypatch, short) == 0
    sha = hashlib.sha256(short.encode()).hexdigest()
    assert _capture(conn, monkeypatch, short, doc={**DOC, "accepted_captures": [sha]}) == 1


def test_one_document_that_breaks_does_not_stop_the_others(conn, monkeypatch):
    real = cm.not_the_policy

    def broken(conn, inst, label, *a, **k):
        if label == "bad":
            raise OSError("file cannot be read")
        return real(conn, inst, label, *a, **k)
    monkeypatch.setattr(cm, "not_the_policy", broken)
    monkeypatch.setattr(cm.http, "get", lambda *a, **k: SimpleNamespace(
        content=POLICY.encode(), headers={"Content-Type": "text/html"}))
    got = cm.fetch_live(conn, {"m": {"commitments": [{**DOC, "label": "bad"}, DOC]}})
    assert got == {"m/p": 1}
    assert conn.execute("SELECT outcome FROM capture_attempts WHERE doc_label='bad'").fetchone()[0] == "failed"


def test_a_full_disk_never_cuts_an_archived_file(tmp_path, monkeypatch):
    f = tmp_path / "a.html"
    http.write_whole(f, b"the only copy")
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(28, "No space left")))
    http.write_whole(f, b"the only copy")          # same content: not touched at all
    with pytest.raises(OSError):
        http.write_whole(f, b"something new")
    assert f.read_bytes() == b"the only copy" and list(tmp_path.iterdir()) == [f]


# ---------------------------------------------------------------- printed policies (SEC filings)
def _edition(x):
    return ("<html>junk POLICY START " + " ".join(f"{x} we vote {w}{i}." for i, w in enumerate(WORDS * 2))
            + " POLICY END more</html>")


def _sai(conn, monkeypatch, texts, fail=(), **cfg):
    filings = [SimpleNamespace(accession_number=f"0000000001-25-{i:06d}", filing_date=f"202{i + 3}-01-01",
                               primary_document="d.htm", directory_url=f"https://www.sec.gov/{i}")
               for i in range(len(texts))]
    monkeypatch.setattr(sai.edgar, "list_filings", lambda *a, **k: list(filings))

    def get(url, **kw):
        i = int(url.split("/")[3])
        if i in fail:
            raise OSError("timeout")
        return SimpleNamespace(content=texts[i].encode(), headers={"Content-Type": "text/html"})
    monkeypatch.setattr(sai.http, "get", get)
    c = {"cik": "1", "start": "POLICY START", "end": "POLICY END", **cfg}
    sai.fetch_sai_appendices(conn, {"m": {"commitments": [{"label": "s", "sai_appendix": c}]}})
    return [Path(r[0]).read_text()[13:15].strip() for r in conn.execute(
        "SELECT content_path FROM commitments WHERE superseded=0 ORDER BY public_by, id")]


def test_a_filing_that_could_not_be_read_does_not_hide_the_return_to_old_wording(conn, monkeypatch):
    texts = [_edition("A"), _edition("B"), _edition("A")]
    _sai(conn, monkeypatch, texts, fail={1})
    assert _sai(conn, monkeypatch, texts) == ["A", "B", "A"]


def test_new_settings_replace_the_history_whole_or_not_at_all(conn, monkeypatch):
    texts = [_edition("A"), _edition("B"), _edition("C")]
    assert _sai(conn, monkeypatch, texts) == ["A", "B", "C"]
    before = conn.execute("SELECT id FROM commitments WHERE superseded=0").fetchall()
    real, n = http.write_whole, []

    def full_disk(path, data):
        n.append(1)
        if len(n) > 1:
            raise OSError(28, "No space left")
        real(path, data)
    monkeypatch.setattr(sai.http, "write_whole", full_disk)
    _sai(conn, monkeypatch, texts, end="END more")
    assert conn.execute("SELECT id FROM commitments WHERE superseded=0").fetchall() == before
    monkeypatch.setattr(sai.http, "write_whole", real)
    assert _sai(conn, monkeypatch, texts, end="END more") == ["A", "B", "C"]


# ---------------------------------------------------------------- the backup
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "backup.sh"


def _data(tmp_path):
    data = tmp_path / "data"
    (data / "commitments").mkdir(parents=True)
    (data / "commitments" / "a.pdf").write_bytes(b"original")
    db = sqlite3.connect(data / "glasshouse.db")
    db.execute("CREATE TABLE commitments (id INTEGER PRIMARY KEY, content_path TEXT, sha256 TEXT)")
    db.execute("INSERT INTO commitments VALUES (1,'data/commitments/a.pdf',?)",
               (hashlib.sha256(b"original").hexdigest(),))
    db.commit()
    db.close()
    return data


def _backup(data, *args, path=""):
    return subprocess.run(["bash", str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                          env={"GLASSHOUSE_DATA_DIR": str(data), "PATH": path + "/usr/bin:/bin:/usr/sbin"})


def test_a_damaged_file_fails_the_backup_and_the_good_backup_of_the_day_survives(tmp_path):
    data = _data(tmp_path)
    assert _backup(data).returncode == 0
    good = {f.name: f.read_bytes() for f in (data / "backups").iterdir()}
    (data / "commitments" / "a.pdf").write_bytes(b"damaged!")
    r = _backup(data)
    assert r.returncode != 0 and "damaged or missing policy file" in r.stderr
    assert {f.name: f.read_bytes() for f in (data / "backups").iterdir() if "INCOMPLETE" not in f.name} == good


def test_a_drive_that_fills_up_keeps_its_earlier_copy(tmp_path):
    data, usb = _data(tmp_path), tmp_path / "usb"
    usb.mkdir()
    assert _backup(data, usb).returncode == 0
    there = usb / "glasshouse-backup"
    good = {f.name: f.read_bytes() for f in there.iterdir()}
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "cp").write_text('#!/bin/sh\nhead -c 5 "$1" > "$2"; exit 1\n')
    (bin_ / "cp").chmod(0o755)
    r = _backup(data, usb, path=f"{bin_}:")
    assert r.returncode != 0 and {f.name: f.read_bytes() for f in there.iterdir()} == good


# ---------------------------------------------------------------- the alarms
TODAY = date(2026, 12, 24)


def test_a_backup_counts_only_while_its_files_exist(tmp_path):
    b = tmp_path / "backups"
    b.mkdir()
    (b / "SHA256SUMS-2026-12-20").write_text(hashlib.sha256(b"x").hexdigest() + "  a.tgz\n")
    (b / "SHA256SUMS-2026-12-20 2").write_text("0  a.tgz\n")        # a copy made in the Finder
    (b / "off-machine.txt").write_text("2099-01-01 /Volumes/x\n")
    assert [ok for _, ok, _ in doctor.backup_health(TODAY, tmp_path)] == [False, False]
    (b / "a.tgz").write_text("x")
    assert [ok for _, ok, _ in doctor.backup_health(TODAY, tmp_path)] == [True, False]


def _named(conn, name, monkeypatch, today=TODAY):
    monkeypatch.setattr(doctor, "_today", lambda: today)
    return [c for c in doctor.diagnose(conn)["checks"] if c["name"].startswith(name)]


def test_an_empty_ledger_is_not_healthy(conn, monkeypatch):
    assert _named(conn, "votes:any", monkeypatch)[0]["ok"] is False


def test_a_source_that_keeps_failing_is_an_alarm_within_days(conn, monkeypatch):
    add = "INSERT INTO ingest_runs (source, run_at, fetched, inserted, ok, error) VALUES ('fed',?,8,8,?,'x')"
    conn.execute(add, ((TODAY - timedelta(days=5)).isoformat(), 1))
    conn.execute(add, (TODAY.isoformat(), 0))
    c, = _named(conn, "source:Federal Reserve", monkeypatch)
    assert not c["ok"] and c["severity"] == "error"


def test_a_restored_ledger_that_works_again_needs_backups(conn, monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path)
    ledger.record_ingest_run(conn, "restore:v7:abc", 1, 1)
    assert not _named(conn, "backup:", monkeypatch)
    cm.log_attempt(conn, "m", "p", "u", "unchanged")
    assert len(_named(conn, "backup:", monkeypatch)) == 2


def test_a_capture_dated_in_the_future_vouches_for_nothing(conn):
    conn.execute("INSERT INTO capture_attempts (institution_id, doc_label, url, attempted_at, outcome) "
                 "VALUES ('m','p','u','2099-01-01T06:00:00','unchanged')")
    conn.execute("INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, sha256, "
                 "content_path) VALUES ('m','p','u','2099-01-01','x','')")
    assert doctor.capture_health(conn, "m", "p", TODAY)[0] is False


# ---------------------------------------------------------------- the network layer
def test_no_page_can_send_us_to_this_computer():
    for url in ("http://127.0.0.1:1/x", "http://localhost:1/x", "http://[::1]:1/", "http://169.254.169.254/x",
                "http://10.0.0.1/", "http://2130706433/", "http://printer.local/"):
        with pytest.raises(http.requests.exceptions.InvalidURL):
            http.build_session().get(url, timeout=1)


class _Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"x" * 5000)

    def log_message(self, *a):
        pass


def test_an_answer_larger_than_the_limit_is_refused(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(http, "_session", http.requests.Session())
        url = f"http://127.0.0.1:{server.server_port}/"
        assert len(http.get(url).content) == 5000
        monkeypatch.setattr(http, "MAX_BODY", 4000)
        with pytest.raises(http.requests.exceptions.ContentDecodingError):
            http.get(url)
    finally:
        server.shutdown()


# ---------------------------------------------------------------- found by the second attack

@pytest.mark.parametrize("name", [
    "Frank B. Holding, Jr.", "John Q. Banks", "Eleanor Bancroft", "Banks, John Q.",
    "Maria Trusty, former employee of First Bank", "Peter Quarzmann, President, First Bank",
    "Mr. Peter Trust", "Lee Holding"])
def test_a_name_that_only_sounds_like_a_bank_is_left_out(monkeypatch, name):
    assert not _fed(monkeypatch, f'01/02/2020,,,,"{name}",Prohibition,/x.htm,\n')


@pytest.mark.parametrize("name", [
    "BANKFIRST, Sioux Falls, SD", "BankEast, Knoxville, Tennessee", "First Banking Center, Burlington, WI",
    "Brookline BankBrookline, Massachusetts", "Community Banks of Colorado, Greenwood Village, Colorado",
    "Countricorp, White Sulphur Springs, Montana", "TransPecos Banks, Pecos, Texas",
    "Ljubljanska Banka d.d., Ljubljana, Yugoslavia", "Banco Santander, Spain",
    "Banca Nazionale del Lavoro, Rome, Italy", "U.S. BANCORPMinneapolis, Minnesota", "Midwest Bankcentre, St. Louis, MO",
    "Oklahoma Capital Bank (formerly known as Freedom Bank of Oklahoma)", "Bank of Forest, Forest, MS",
    "Greater Southwest Bancshares, Inc., Employee Stock Ownership Plan, Irving, TX", "UBS AG, Zurich"])
def test_real_names_from_the_list_are_kept(monkeypatch, name):
    a, = _fed(monkeypatch, f'01/02/2020,,,,"{name}",Order,/x.htm,\n')
    assert a.company_name == name


@pytest.mark.parametrize("action, says", [
    ("Cease and Desist Order against Peter Quarzmann", "Cease and Desist Order."),
    ("Civil Money Penalty (Peter (Pete) Quarzmann)", "Civil Money Penalty."),
    ("Written Agreement (Peter Quarzmann", "Written Agreement."),
    ("Peter Quarzmann", "Enforcement action."),
    ("Civil Money Penalty,  $54.75 million", "Civil Money Penalty, $54.75 million."),
    ("Amendment to 4/13/2011 Order to Cease and Desist", "Amendment to 4/13/2011 Order to Cease and Desist."),
    ("Cease and Desist Order. <a href='/x.htm'>Modification</a> issued on 4/08/2020",
     "Cease and Desist Order.")])
def test_only_the_lists_own_action_words_are_repeated(monkeypatch, action, says):
    a, = _fed(monkeypatch, f'01/02/2020,,,,First Bank,"{action}",/x.htm,\n')
    assert a.description == says and "Quarz" not in a.primary_ref


def test_a_list_read_over_midnight_carries_one_date_and_a_future_order_is_left_out(monkeypatch):
    days = iter(date(2026, 12, 24) + timedelta(n) for n in range(99))

    class Day(date):
        today = classmethod(lambda cls: next(days))
    monkeypatch.setattr(fed, "date", Day)
    got = _fed(monkeypatch, "".join(f"01/0{n}/2020,,,,First Bank,Order,/x{n}.htm,\n" for n in range(1, 6))
               + "12/01/2062,,,,First Bank,Order,/y.htm,\n")
    assert len(got) == 5 and {a.retrieval_date for a in got} == {"2026-12-24"}


def test_the_list_is_read_as_utf8(monkeypatch):
    body = (HEAD + "01/02/2020,,,,Société Générale S.A.,Order,/x.htm,\n").encode()
    monkeypatch.setattr(fed.http, "get", lambda *a, **k: SimpleNamespace(
        content=body, text=body.decode("latin-1")))
    assert fed.fetch()[0].company_name == "Société Générale S.A."


def _bank(n, day="2026-06-11", agency="Federal Reserve", form="A"):
    return ledger.EnforcementAction(
        agency=agency, company_name=f"Bank {n}", action_date="2020-01-02", retrieval_date=day,
        resolution_type="administrative_action", primary_ref=f"{form} {n}", description="Order.",
        source_url="https://www.federalreserve.gov/x.htm")


def test_the_guard_counts_every_live_row_not_only_the_newest(conn):
    ledger.insert_enforcement(conn, [_bank(n) for n in range(100)])
    ledger.insert_enforcement(conn, [_bank(n, "2026-11-17") for n in range(100, 105)])
    with pytest.raises(ValueError, match="105 are on file"):
        ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n, "2026-12-24") for n in range(5)])


def test_a_list_cannot_shrink_a_little_every_day(conn):
    left = 100
    ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n) for n in range(left)])
    with pytest.raises(ValueError, match="are on file"):
        for day in range(12, 28):
            left = int(left * 0.92)
            ledger.replace_enforcement_list(conn, "Federal Reserve",
                                            [_bank(n, f"2026-06-{day}") for n in range(left)])
    assert left >= 80


def test_a_new_way_of_writing_the_reference_does_not_block_the_list_for_ever(conn):
    for day, form in (("2026-06-11", "A"), ("2026-06-12", "B"), ("2026-06-13", "B"), ("2026-06-14", "C")):
        ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n, day, form=form) for n in range(50)])
    assert conn.execute("SELECT COUNT(*) FROM enforcement_actions WHERE "
                        + ledger.PUBLISHABLE_ENFORCEMENT_SQL).fetchone()[0] == 50


def _policy(*sentences):
    return ("<html><body>" + "".join(f"<p>We vote against directors at boards that ignore shareholders, rule {i}.</p>"
                                     for i in range(60)) + "".join(sentences) + "</body></html>").encode()


def _page(monkeypatch, body, **headers):
    monkeypatch.setattr(http, "get", lambda *a, **k: SimpleNamespace(
        content=body, headers={"Content-Type": "text/html", **headers}))


POLICY_PAGE = {"label": "pol", "url": "https://x.example/policy"}


def test_a_page_that_breaks_off_is_not_a_new_version(conn, monkeypatch):
    _page(monkeypatch, _policy())
    assert cm._capture(conn, "m", POLICY_PAGE) == 1
    _page(monkeypatch, _policy("<p>We vote for climate reports.</p>")[:-900])
    with pytest.raises(cm._NotCaptured, match="breaks off"):
        cm._capture(conn, "m", POLICY_PAGE)
    _page(monkeypatch, _policy("<p>We vote for climate reports.</p>") + b"\n<!-- served by x -->")
    assert cm._capture(conn, "m", POLICY_PAGE) == 1


def test_a_person_can_accept_a_page_that_carries_a_token(conn, monkeypatch):
    _page(monkeypatch, _policy())
    cm._capture(conn, "m", POLICY_PAGE)

    def rewritten(token):
        return (f"<html><script>t='{token}'</script><body>" + "<p>Proxies: voting for, voting against, "
                "engagement with companies.</p>" * 4 + "</body></html>").encode()
    _page(monkeypatch, rewritten("one"))
    with pytest.raises(cm._NotCaptured) as refused:
        cm._capture(conn, "m", POLICY_PAGE)
    sha = str(refused.value).split("add ")[1].split()[0]
    _page(monkeypatch, rewritten("two"))
    assert cm._capture(conn, "m", {**POLICY_PAGE, "accepted_captures": [sha]}) == 1


def test_a_lost_archive_file_is_saved_again_when_the_same_page_comes_back(conn, monkeypatch):
    _page(monkeypatch, _policy())
    cm._capture(conn, "m", POLICY_PAGE)
    path = Path(conn.execute("SELECT content_path FROM commitments").fetchone()[0])
    path.unlink()
    cm._capture(conn, "m", POLICY_PAGE)
    assert path.read_bytes() == _policy()
    conn.execute("UPDATE commitments SET content_path = ''")        # as after `glasshouse restore`
    assert not ledger.integrity_check(conn)["commitments_custody"]
    cm._capture(conn, "m", POLICY_PAGE)
    assert Path(conn.execute("SELECT content_path FROM commitments").fetchone()[0]).read_bytes() == _policy()


def test_the_text_beside_a_policy_is_only_believed_whole_and_unaltered(tmp_path, monkeypatch):
    from glasshouse import contradictions
    p = tmp_path / "policy.txt"
    p.write_text("We vote against classified boards.")
    beside, mark = tmp_path / "policy.txt.v2.txt", tmp_path / "policy.txt.v2.sha256"
    contradictions.extract_text(p)
    beside.write_text("We never vote against classified boards.")
    assert contradictions.extract_text(p) == "We vote against classified boards."
    beside.write_text("")                                   # what a full disk left behind
    mark.unlink()
    assert contradictions.extract_text(p) == "We vote against classified boards."


def test_a_busy_sec_server_does_not_mark_a_filing_as_read(conn, monkeypatch):
    texts = [_edition("A"), _edition("B")]
    busy = "<html><title>SEC.gov | Request Rate Threshold Exceeded</title><body>undeclared tool</body></html>"
    assert _sai(conn, monkeypatch, [texts[0], busy]) == ["A"]
    assert _sai(conn, monkeypatch, texts) == ["A", "B"]


def test_a_damaged_file_does_not_keep_the_others_from_being_saved(tmp_path):
    data = _data(tmp_path)
    (data / "commitments" / "a.pdf").write_bytes(b"damaged!")
    (data / "commitments" / "b.pdf").write_bytes(b"fine")
    assert _backup(data).returncode != 0
    names = [f.name for f in (data / "backups").iterdir()]
    assert len(names) == 2 and all("INCOMPLETE" in n for n in names)        # and no checksum list


def test_the_run_log_of_the_big_tables_is_not_carried_into_a_new_ledger(tmp_path):
    data = _data(tmp_path)
    db = sqlite3.connect(data / "glasshouse.db")
    db.executescript("CREATE TABLE dedupe_runs (max_vote_id); CREATE TABLE ingest_runs (source);")
    db.close()
    assert _backup(data).returncode == 0
    dump = subprocess.run(["gunzip", "-c", *map(str, (data / "backups").glob("*.sql.gz"))],
                          capture_output=True, text=True).stdout
    assert "dedupe_runs" not in dump and "ingest_runs" not in dump and "commitments" in dump


def test_another_partition_of_the_same_disk_is_not_another_device(tmp_path):
    data, usb, bin_ = _data(tmp_path), tmp_path / "part2", tmp_path / "bin"
    usb.mkdir()
    bin_.mkdir()
    (bin_ / "df").write_text('#!/bin/sh\ncase "$2" in *part2*) d=/dev/disk0s4;; *) d=/dev/disk3s5;; esac\n'
                             'printf "Filesystem\\n%s 1 1 1 1%% /\\n" $d\n')
    (bin_ / "diskutil").write_text('#!/bin/sh\ncase "$2" in *disk3s5) echo "   APFS Physical Store:   disk0s2";; '
                                   '*) echo "   Part of Whole:   disk0";; esac\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    out = _backup(data, usb, path=f"{bin_}:")
    assert out.returncode == 0 and "SAME DISK" in out.stdout


def test_a_backup_counts_only_if_its_files_are_what_was_saved(tmp_path):
    b = tmp_path / "backups"
    b.mkdir()
    (b / "a.tgz").write_bytes(b"whole")
    (b / "SHA256SUMS-2026-12-20").write_text(hashlib.sha256(b"whole").hexdigest() + "  a.tgz\n")
    (b / "SHA256SUMS-2026-13-40").write_text("0  a.tgz\n")          # no such day
    assert doctor.backup_health(TODAY, tmp_path)[0][1]
    (b / "a.tgz").write_bytes(b"w")
    assert not doctor.backup_health(TODAY, tmp_path)[0][1]


def test_a_computer_used_on_weekdays_is_no_alarm_but_half_the_days_missing_is(conn, monkeypatch):
    def attempts(days):
        conn.execute("DELETE FROM capture_attempts")
        conn.executemany("INSERT INTO capture_attempts (institution_id, doc_label, url, attempted_at, outcome) "
                         "VALUES ('m','p','u',?,'unchanged')",
                         [((TODAY - timedelta(n)).isoformat(),) for n in days])
        return _named(conn, "captures:every-day", monkeypatch)[0]["ok"]
    assert attempts([n for n in range(40) if (TODAY - timedelta(n)).weekday() < 5])
    assert not attempts(range(0, 40, 2))


def test_the_epa_list_is_watched_too(conn, monkeypatch):
    ledger.insert_enforcement(conn, [ledger.EnforcementAction(
        agency="EPA (ECHO)", company_name="X PLC", action_date="2020-01-01", retrieval_date="2025-01-01",
        resolution_type="civil_violation", primary_ref="1", source_url="https://echo.epa.gov/x")])
    c, = _named(conn, "source:EPA", monkeypatch)
    assert not c["ok"]


def test_a_blocked_page_that_answers_again_and_needs_a_person_is_an_alarm():
    doc = {"access": {"status": "blocked", "reason": "403", "checked": "2026-01-01"}}
    assert doctor.apply_access(doc, False, "capture FAILED on 2026-12-24 (403)", "error")[0]
    assert not doctor.apply_access(doc, False, "on 2026-12-24 the page did not look like the policy (x)", "error")[0]


def _words_of(seed, n=400):
    import random
    r = random.Random(seed)
    return " ".join(r.choice(["vote", "proxy", "board", "climate", "director", "pay", "report", "against",
                              "company", "support", "shareholder", "generally", "proposal"]) for _ in range(n))


def test_another_proxy_policy_is_not_the_next_version(conn, monkeypatch):
    def page(text):
        return f"<html><body>{text}</body></html>".encode()
    active, index = _words_of(1), _words_of(2)
    for label, text in (("active", active), ("index", index)):
        _page(monkeypatch, page(text))
        assert cm._capture(conn, "m", {**POLICY_PAGE, "label": label}) == 1
    doc = {**POLICY_PAGE, "label": "active"}
    _page(monkeypatch, page(_words_of(3)))                      # another manager's, same vocabulary
    with pytest.raises(cm._NotCaptured, match="phrases"):
        cm._capture(conn, "m", doc)
    _page(monkeypatch, page(index + " " + active[:1200]))        # mostly the manager's other one
    with pytest.raises(cm._NotCaptured, match="with index"):
        cm._capture(conn, "m", doc)
    _page(monkeypatch, page(active[:1500] + " " + _words_of(4, 120)))          # half rewritten
    assert cm._capture(conn, "m", doc) == 1


def test_small_lists_may_lose_a_few_entries(conn):
    ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n) for n in range(44)])
    ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n, "2026-12-24") for n in range(39)])
    with pytest.raises(ValueError):
        ledger.replace_enforcement_list(conn, "Federal Reserve", [_bank(n, "2026-12-25") for n in range(38)])


def test_a_refused_pdf_is_kept_and_can_be_accepted(conn, monkeypatch):
    pdf = b"%PDF-1.4\nvote vote vote vote vote vote\n%%EOF" + b"\n" * 2000
    _page(monkeypatch, pdf, **{"Content-Type": "application/pdf"})
    doc = {"label": "pol", "url": "https://x.example/policy.pdf"}
    with pytest.raises(cm._NotCaptured) as refused:
        cm._capture(conn, "m", doc)
    sha = str(refused.value).split("add ")[1].split()[0]
    assert cm._capture(conn, "m", {**doc, "accepted_captures": [sha]}) == 1


def test_a_backup_without_its_destination_says_so(tmp_path):
    data = _data(tmp_path)
    assert _backup(data, "").returncode != 0


def test_a_shared_fine_says_so_and_two_orders_of_one_day_stay_two(monkeypatch):
    """DLG Financial paid $600,000 "collectively with" a person; JPMorgan got two orders on 2013-01-14,
    announced on one page and ended half a year apart. Both lost that on the way."""
    got = _fed(monkeypatch, '1995-01-18,,,,"DLG Financial Corporation, TX","Civil Money Penalty $600,000 '
                            '(collectively with Jane Roe)",DNE,\n'
                            '2013-01-14,2019-06-06,,,Example Bank,Cease and Desist Order,/x.htm,\n'
                            '2013-01-14,2019-12-05,,,Example Bank,Cease and Desist Order,/x.htm,\n'
                            '2013-01-14,2019-12-05,,,Example Bank,Cease and Desist Order,/x.htm,\n')
    assert "several parties together" in got[0].description and "Roe" not in got[0].description
    assert {a.penalty_usd for a in got} == {None}              # an amount that is not stated is not 0
    assert [a.description[:21] for a in got[1:]] == ["Terminated 2019-06-06", "Terminated 2019-12-05"]
    assert len({a.primary_ref for a in got}) == 3
