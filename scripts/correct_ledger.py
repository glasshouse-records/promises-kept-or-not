#!/usr/bin/env python3
"""Apply the corrections of 2026-12-24 to a COPY of the ledger. The original is only read.

    .venv/bin/python scripts/correct_ledger.py            # data/glasshouse.db -> data/glasshouse.corrected.db

What it does, in order, printing each count (docs/CORRECTIONS.md explains them):
  1. legacy filings whose header names the wrong year get their true reporting period;
  2. 13-F filings stated in thousands are converted to dollars;
  3. votes that a later amendment replaces are flagged, repeats are counted once.
It can be stopped and started again: a half-done copy is thrown away and made anew.
Penalties need no step here: publish.py leaves out every row that is not on an official list.
"""

from __future__ import annotations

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


def main(argv: list[str]) -> int:
    source = Path(argv[0]) if argv else ledger.DB_PATH
    if not source.is_file():
        print(f"no ledger at {source}")
        return 1
    copy, part = source.with_name("glasshouse.corrected.db"), source.with_name("glasshouse.part.db")
    if copy.exists():
        print(f"{copy} is already there: use it, or move it away first")
        return 1
    # A closed, complete copy, also while a routine is writing to the original.
    for leftover in source.parent.glob("glasshouse.part.db*"):
        leftover.unlink()
    subprocess.run(["sqlite3", str(source), f".backup '{part}'"], check=True)
    for what, result in correct(part).items():
        print(f"  {what}: {result if not isinstance(result, list) else len(result)}"
              + (f"  {', '.join(result[:12])}" if isinstance(result, list) and result else ""))
    part.rename(copy)
    print(f"""
The corrected copy is {copy}. Nothing else was changed. To use it:
  mv {source} {source}.before-correction
  mv {copy} {source}
  .venv/bin/glasshouse ingest enforcement --source all
  .venv/bin/glasshouse engine build""")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
