"""The one-time correction works on a copy and leaves the original alone."""

import hashlib
import importlib.util
from pathlib import Path

from glasshouse import ledger

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/correct_ledger.py"
spec = importlib.util.spec_from_file_location("correct_ledger", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def _filing(c, acc, period, filed, form="N-PX", cik="1"):
    c.execute("INSERT INTO filings (accession, cik, institution_id, form_type, filing_date,"
              " period_of_report, source_url, retrieval_date) VALUES (?,?,'a',?,?,?,'https://x/','2026-01-01')",
              (acc, cik, form, filed, period))


def _vote(c, acc, day, how="FOR"):
    c.execute("INSERT INTO votes (accession, issuer_name, cusip, meeting_date, vote_description,"
              " vote_source, how_voted, shares_voted, vote_series) VALUES (?,'CO','1',?,'Report',"
              "'SECURITY HOLDER',?,10,'S1')", (acc, day, how))


def test_the_copy_is_corrected_and_the_original_is_not_touched(tmp_path, capsys):
    src = tmp_path / "glasshouse.db"
    c = ledger.connect(src)
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('a','A')")
    _filing(c, "WRONG-YEAR", "2022-06-30", "2023-08-28")
    _vote(c, "WRONG-YEAR", "05/18/2023")
    _filing(c, "LATE", "2022-06-30", "2023-08-28", cik="2")        # a late report of the year before
    _vote(c, "LATE", "05/18/2022")
    _filing(c, "FIRST", "06/30/2024", "2024-08-01", cik="3")
    _filing(c, "AMENDED", "06/30/2024", "2024-09-01", "N-PX/A", cik="3")
    _vote(c, "FIRST", "05/18/2024", "AGAINST")
    _vote(c, "AMENDED", "05/18/2024", "FOR")
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    assert script.main([str(src)]) == 0
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    new = ledger.connect(tmp_path / "glasshouse.corrected.db")
    periods = dict(new.execute("SELECT accession, period_of_report FROM filings").fetchall())
    assert periods["WRONG-YEAR"] == "2023-06-30" and periods["LATE"] == "2022-06-30"
    counted = [r[0] for r in new.execute("SELECT accession FROM votes WHERE is_duplicate = 0")]
    assert "AMENDED" in counted and "FIRST" not in counted
    assert "header period 2022-06-30 overridden" in new.execute(
        "SELECT notes FROM filings WHERE accession='WRONG-YEAR'").fetchone()[0]
    assert script.main([str(src)]) == 1                            # never overwrites a finished copy
