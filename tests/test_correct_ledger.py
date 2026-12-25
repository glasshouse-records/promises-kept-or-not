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


def _ready(tmp_path):
    """A ledger whose last records are still in the -wal file, and its corrected copy."""
    src = tmp_path / "glasshouse.db"
    c = ledger.connect(src)
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('a','A')")
    _filing(c, "F", "06/30/2024", "2024-08-01")
    c.commit()
    assert script.main([str(src)]) == 0
    return src, c


def test_the_swap_takes_the_write_ahead_file_along_and_keeps_both_ledgers_whole(tmp_path):
    src, c = _ready(tmp_path)
    saved = {n: (tmp_path / n).read_bytes() for n in ("glasshouse.db", "glasshouse.db-wal")}
    c.close()
    for n, data in saved.items():                 # as after a crash: records only in the -wal
        (tmp_path / n).write_bytes(data)
    assert script.main(["--use", str(src)]) == 0
    assert ledger.connect(src).execute("SELECT COUNT(*) FROM dedupe_runs").fetchone()[0]   # the corrected one
    old = ledger.connect(tmp_path / "glasshouse.before-correction.db")
    assert not old.execute("SELECT COUNT(*) FROM dedupe_runs").fetchone()[0]
    assert old.execute("SELECT COUNT(*) FROM filings").fetchone()[0] == 1


def test_a_copy_that_is_older_than_the_ledger_is_not_used(tmp_path, capsys):
    src, c = _ready(tmp_path)
    _filing(c, "NEW", "06/30/2024", "2024-09-01")
    c.commit()
    c.close()
    assert script.main(["--use", str(src)]) == 1 and "filings" in capsys.readouterr().out
    assert script.main([str(src)]) == 1
    assert not (tmp_path / "glasshouse.before-correction.db").exists()


def test_no_swap_while_a_program_has_the_ledger_open(tmp_path, capsys):
    src, c = _ready(tmp_path)
    assert script.main(["--use", str(src)]) == 1 and "open" in capsys.readouterr().out
    c.close()
    assert script.main(["--use", str(src)]) == 0


def test_a_disk_that_is_too_full_is_named_before_anything_is_written(tmp_path, capsys, monkeypatch):
    """2026-12-25: the real ledger has 18 GB and the disk had 13 GB free."""
    src, c = _ready(tmp_path)
    (tmp_path / "glasshouse.corrected.db").unlink()
    size = sum(p.stat().st_size for p in tmp_path.glob("glasshouse.db*"))
    monkeypatch.setattr(script.shutil, "disk_usage", lambda _: (0, 0, size))      # the copy, and no room to work
    before = sorted(p.name for p in tmp_path.iterdir())
    assert script.main([str(src)]) == 1 and "free" in capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    c.close()
