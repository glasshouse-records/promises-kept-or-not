#!/usr/bin/env python3
"""Apply the corrections of 2026-12-24 to a COPY of the ledger. The original is only read.

    .venv/bin/python scripts/correct_ledger.py            # data/glasshouse.db -> data/glasshouse.corrected.db
    .venv/bin/python scripts/correct_ledger.py --use      # the copy takes the ledger's place, which is kept

What it does, in order, printing each count (docs/CORRECTIONS.md explains them):
  1. legacy filings whose header names the wrong year get their true reporting period;
  2. 13-F filings stated in thousands are converted to dollars;
  3. votes that a later amendment replaces are flagged, repeats are counted once.
It can be stopped and started again: a half-done copy is thrown away and made anew.
Penalties need no step here: publish.py leaves out every row that is not on an official list.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from glasshouse import ledger  # noqa: E402
from glasshouse.ingest.legacy_period import PERIOD, WINDOW  # noqa: E402


def _in_window(day: str | None) -> bool:
    """A value that is no date (the ledger keeps it as filed) is not in the window."""
    try:
        return WINDOW[0] <= date.fromisoformat(day or "") <= WINDOW[1]
    except ValueError:
        return False


def correct_periods(conn) -> list[str]:
    """A filing made between July 2023 and June 2024 whose every meeting lies between July
    2022 and June 2023 is the report for that year, whatever its header says."""
    done = []
    for acc, header in conn.execute(
            "SELECT accession, period_of_report FROM filings WHERE form_type IN ('N-PX', 'N-PX/A') "
            "AND filing_date BETWEEN '2023-07-01' AND '2024-06-30' "
            "AND period_of_report NOT IN (?, '06/30/2023')", (PERIOD,)).fetchall():
        days = [r[0] for r in conn.execute(
            f"SELECT DISTINCT {ledger.iso_meeting_date()} FROM votes WHERE accession = ?", (acc,))]
        if not days or not all(_in_window(d) for d in days):
            continue
        conn.execute("UPDATE filings SET period_of_report = ?, notes = TRIM(IFNULL(notes, '') || "
                     "' ' || ?) WHERE accession = ?",
                     (PERIOD, f"header period {header} overridden to {PERIOD}: all {len(days)} "
                      f"meeting days lie in {WINDOW[0]}..{WINDOW[1]}.", acc))
        done.append(acc)
    conn.commit()
    return done


def correct(copy: Path) -> dict:
    conn = ledger.connect(copy)
    before = conn.execute("SELECT COUNT(*) FROM votes WHERE is_duplicate = 1").fetchone()[0]
    out = {"periods corrected": correct_periods(conn),
           "13-F filings converted": ledger.correct_13f_units(conn),
           "vote lines not counted, before": before,
           "vote lines not counted, after": ledger.dedupe_votes(conn)}
    out["still blocking a release"] = ledger.promotion_blockers(conn)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return out


def grown_since(source: Path, copy: Path) -> list[str]:
    """Tables whose newest row is not in the copy."""
    def tops(path: Path) -> dict:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return {t: db.execute(f'SELECT MAX(rowid) FROM "{t}"').fetchone()[0] or 0 for (t,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
        finally:
            db.close()
    new = tops(copy)
    return sorted(t for t, top in tops(source).items() if top > new.get(t, 0))


def use(source: Path, copy: Path) -> int:
    """The copy takes the ledger's place. The ledger's -wal file can hold its newest
    records: they are written into the ledger before it is moved, and the file never ends up beside the copy."""
    if not copy.is_file():
        print(f"no corrected copy at {copy}: run this script without --use first")
        return 1
    if grown := grown_since(source, copy):
        print(f"the ledger has new rows since the copy was made ({', '.join(grown)}). "
              f"Move {copy} away and make it anew")
        return 1
    files = [str(p) for s in ("", "-wal", "-shm") if (p := Path(f"{source}{s}")).exists()]
    holders = subprocess.run(["lsof", "-t", *files], capture_output=True, text=True).stdout.split()
    if holders:
        print(f"the ledger is open in {len(holders)} program(s) (process {', '.join(holders)}): "
              "close them, then run this again")
        return 1
    old = source.with_name("glasshouse.before-correction.db")
    if old.exists():
        print(f"{old} is already there: move it away first")
        return 1
    # The newest records go from the -wal file into the ledger first: then one rename moves all of it.
    conn = sqlite3.connect(source)
    busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    conn.close()
    if busy or (wal := Path(f"{source}-wal")).exists() and wal.stat().st_size:
        print("the ledger is in use: close every program that reads it, then run this again")
        return 1
    for s in ("-wal", "-shm"):
        Path(f"{source}{s}").unlink(missing_ok=True)
    source.rename(old)
    copy.rename(source)
    print(f"""{source} is the corrected ledger now; the one before it is {old}. Next:
  .venv/bin/glasshouse ingest enforcement --source all
  .venv/bin/glasshouse engine build""")
    return 0


def main(argv: list[str]) -> int:
    swap, argv = "--use" in argv, [a for a in argv if a != "--use"]
    source = Path(argv[0]) if argv else ledger.DB_PATH
    if not source.is_file():
        old = source.with_name("glasshouse.before-correction.db")
        print(f"no ledger at {source}" + (f". The swap was cut short: rename {old} back to {source.name}, then "
                                         "run this with --use again" if old.is_file() else ""))
        return 1
    copy, part = source.with_name("glasshouse.corrected.db"), source.with_name("glasshouse.part.db")
    if swap:
        return use(source, copy)
    if copy.exists():
        print(f"{copy} is already there: move it away first, or put it in place with --use")
        return 1
    # A closed, complete copy, also while a routine is writing to the original.
    for leftover in source.parent.glob("glasshouse.part.db*"):
        leftover.unlink()
    # The copy, and as much as half of it again while its rows are being changed.
    need = sum(p.stat().st_size for p in source.parent.glob(f"{source.name}*")) * 3 // 2
    if (free := shutil.disk_usage(source.parent)[2]) < need:
        print(f"the disk is too full: this needs {need / 1e9:.0f} GB free, there are {free / 1e9:.0f} GB. "
              "Nothing was written")
        return 1
    subprocess.run(["sqlite3", str(source), f".backup '{part}'"], check=True)
    for what, result in correct(part).items():
        print(f"  {what}: {result if not isinstance(result, list) else len(result)}"
              + (f"  {', '.join(result[:12])}" if isinstance(result, list) and result else ""))
    part.rename(copy)
    print(f"""
The corrected copy is {copy}. Nothing else was changed. To put it in place:
  .venv/bin/python scripts/correct_ledger.py --use""")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
