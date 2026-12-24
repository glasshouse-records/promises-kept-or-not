"""Mechanical enforcement of Glasshouse invariants that regex/Semgrep can't catch
without false positives (multiline SQL, cross-statement guards).

These scan the actual source: a violation fails CI even if no test exercises
the offending path — the point is to make the project's fatal-mistake classes
impossible to merge, not merely unlikely.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "glasshouse"


def _py_files() -> list[Path]:
    return list(SRC.rglob("*.py"))


def test_no_unfiltered_sum_of_shares_voted():
    """Every SUM(shares_voted) must scope to is_duplicate = 0 within the same
    SQL string literal. N-PX has ~5% as-filed duplicates; an unfiltered sum
    fabricates a false public share count (found inflating up to 6x)."""
    offenders = []
    for path in _py_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                sql = node.value
                if re.search(r"(?i)sum\s*\(\s*[a-z_.]*shares_voted", sql):
                    if "is_duplicate" not in sql:
                        offenders.append(f"{path.name}: {sql[:80]}")
    assert not offenders, (
        "SUM(shares_voted) without is_duplicate filter in same query:\n"
        + "\n".join(offenders))


OUTGOING_MODULES = {"smtplib", "imaplib", "ftplib", "telnetlib", "tweepy", "atproto", "mastodon",
                    "praw", "slack_sdk", "github", "webbrowser"}
AI_MODULES = {"anthropic", "openai", "litellm", "mistralai", "cohere", "transformers"}
NETWORK_MODULES = {"requests", "httpx", "aiohttp", "urllib3", "socket"}
WRITE_VERBS = {"post", "put", "patch", "delete", "request", "send"}
OUTGOING_COMMAND = re.compile(r"\bgit\b.{0,20}\bpush\b|\bgh (pr|release|api|gist|issue)\b|\bcurl\b|\bmail\b -s",
                              re.IGNORECASE)


def outgoing_paths(source: str, filename: str) -> list[str]:
    """Every way this source could send, publish, or hand text to an AI provider."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = ([node.module or ""] if isinstance(node, ast.ImportFrom)
                     else [a.name for a in node.names])
            for top in {n.split(".")[0] for n in names}:
                if (top in OUTGOING_MODULES | AI_MODULES
                        or (top in NETWORK_MODULES and filename != "http.py")):
                    found.append(f"{filename}:{node.lineno} imports {top}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            base = node.func.value
            if (node.func.attr in WRITE_VERBS and isinstance(base, ast.Name)
                    and base.id in {"http", "requests", "session", "_session", "client"}):
                found.append(f"{filename}:{node.lineno} calls {base.id}.{node.func.attr}")
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and OUTGOING_COMMAND.search(node.value) and "\n" not in node.value.strip()):
            found.append(f"{filename}:{node.lineno} names the command {node.value[:40]!r}")
    return found


def test_nothing_in_the_code_can_send_publish_or_call_an_ai():
    """Publishing is the owner's act, outside this code. So the code holds no way to do it:
    no mail or social client, no HTTP write, no push, no AI provider."""
    offenders = [x for p in _py_files() for x in outgoing_paths(p.read_text(), p.name)]
    assert not offenders, "\n".join(offenders)


def test_the_outgoing_check_notices_each_kind():
    for bad in ("import smtplib", "from anthropic import Anthropic", "import requests",
                "http.post('https://x', data=d)", "run('git push origin main')"):
        assert outgoing_paths(bad, "x.py"), bad
    assert not outgoing_paths("http.get('https://www.sec.gov')", "x.py")


def test_meeting_dates_sort_chronologically_not_lexicographically(tmp_path):
    """Live bug (found in strategic review, 2026-08-25): meeting_date is stored
    as US 'MM/DD/YYYY', so MAX()/ORDER BY sorts LEXICOGRAPHICALLY — '12/31/2024'
    ranks above '06/30/2025'. On the real ledger MAX() returned 12/31/2024 while
    the latest meeting was 2025-06-30. Any 'latest' or date-range query was
    silently wrong; a trustee-facing 'last three years' filter would have been
    too. Fixed by sorting on an ISO expression."""
    from glasshouse import ledger
    from glasshouse.ledger import ISO_MEETING_DATE
    c = ledger.connect(tmp_path / "d.db")
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('x','X')")
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, "
              "source_url, retrieval_date) VALUES ('A','1','x','N-PX','u','2025-01-01')")
    for md in ("12/31/2024", "06/30/2025", "01/15/2023"):
        c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, "
                  "vote_description, how_voted, is_duplicate) VALUES "
                  "('A','CO','C',?,'p','FOR',0)", (md,))
    c.commit()
    # naive MAX() picks the December date — the bug
    assert c.execute("SELECT MAX(meeting_date) FROM votes").fetchone()[0] == "12/31/2024"
    # the ISO expression picks the true latest
    latest = c.execute(f"SELECT MAX({ISO_MEETING_DATE}) FROM votes").fetchone()[0]
    assert latest == "2025-06-30"
    earliest = c.execute(f"SELECT MIN({ISO_MEETING_DATE}) FROM votes").fetchone()[0]
    assert earliest == "2023-01-15"


def test_meeting_dates_without_zero_padding_still_sort_as_dates():
    """Found 2026-11-16: one filer's 2026 N-PX writes 9/30/2025 and 1/6/2026.
    The ISO helper only recognised 09/30/2025, so 135,766 vote rows had no
    year and fell out of every by-year figure."""
    import sqlite3

    from glasshouse.ledger import iso_meeting_date
    c = sqlite3.connect(":memory:")
    got = [c.execute(f"SELECT {iso_meeting_date('?')}".replace("?", "?1"), (v,)).fetchone()[0]
           for v in ("9/30/2025", "1/6/2026", "12/1/2025", "06/30/2025", "2024-05-20", "", "n/a")]
    assert got == ["2025-09-30", "2026-01-06", "2025-12-01", "2025-06-30", "2024-05-20", "", "n/a"]


def test_two_digit_year_meeting_dates_become_iso():
    """Found 2026-11-19: one Wellington N-PX (0001104659-24-093332) writes
    01/23/24 and 11/02/23. The ISO helper passed them through unchanged, so
    they sorted before every 20xx date (coverage showed '01/23/24 -> ...')
    and 2 shipped proposal_decisions rows had a non-ISO meeting_date."""
    import sqlite3

    from glasshouse.ledger import iso_meeting_date
    c = sqlite3.connect(":memory:")
    got = [c.execute(f"SELECT {iso_meeting_date('?1')}", (v,)).fetchone()[0]
           for v in ("01/23/24", "11/02/23", "1/6/26", "06/30/2025", "2024-05-20", "")]
    assert got == ["2024-01-23", "2023-11-02", "2026-01-06", "2025-06-30", "2024-05-20", ""]
