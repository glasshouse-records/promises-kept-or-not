"""scripts/routine.sh: the unattended daily capture.

Run in a scratch copy of the project with a fake `glasshouse` that only records
its calls, so the test never touches the network or the real ledger.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAKE = """#!/bin/sh
echo "$*" >> "$(dirname "$0")/../../calls.txt"
case "$1" in doctor) echo "[ok ] fake"; [ -n "$FAKE_DOCTOR" ] && echo "$FAKE_DOCTOR";; esac
exit 0
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "backup.sh").write_text('echo backup >> calls.txt\n')
    shutil.copy(ROOT / "scripts" / "routine.sh", tmp_path / "scripts" / "routine.sh")
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "glasshouse"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    return tmp_path


def _run(project: Path, doctor: str = "") -> subprocess.CompletedProcess:
    env = {**os.environ, "FAKE_DOCTOR": doctor}
    return subprocess.run(["sh", str(project / "scripts" / "routine.sh")],
                          capture_output=True, text=True, timeout=60, env=env)


def test_routine_runs_every_step_when_nothing_else_is_writing(project: Path) -> None:
    out = _run(project)
    assert out.returncode == 0, out.stdout + out.stderr
    calls = (project / "calls.txt").read_text()
    assert "ingest commitments" in calls and "doctor" in calls
    assert "ingest enforcement --source fed" in calls
    assert "backup" in calls                       # none yet, so one is made
    (project / "data" / "backups").mkdir()
    (project / "data" / "backups" / "SHA256SUMS-2099-01-01").touch()
    (project / "calls.txt").write_text("")
    _run(project)
    assert "backup" not in (project / "calls.txt").read_text()     # a fresh one is enough


def test_routine_refuses_to_run_beside_another_writing_job(project: Path) -> None:
    # A process whose command line reads like a running ingest (the same pattern
    # the scheduled task used to check by hand before calling the script).
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                              "glasshouse", "ingest", "nport"])
    try:
        # Popen returns before the child has exec'd; wait (bounded) until ps shows it.
        for _ in range(50):
            ps = subprocess.run(["ps", "-Aww", "-o", "command"], capture_output=True, text=True)
            if "glasshouse ingest nport" in ps.stdout:
                break
            time.sleep(0.1)
        out = _run(project)
    finally:
        other.kill()
        other.wait()
    assert out.returncode == 3, out.stdout + out.stderr
    assert "skipped: another Glasshouse job was running" in out.stdout
    assert not (project / "calls.txt").exists(), "no step may run beside a writer"


def test_a_stale_source_is_surfaced_but_documented_blocks_are_not(project: Path) -> None:
    """OFAC sat 21 days past its 14-day budget unseen: the doctor said WRN and
    the routine only surfaced ERR. Stale sources now reach the human."""
    stale = "  [WRN] source:OFAC (SDN): last successful ingest 2026-11-27 (21d ago; budget 14d)"
    out = _run(project, doctor=stale)
    assert out.returncode == 1 and "source:OFAC" in out.stdout
    known = ("  [WRN] blocked:World Bank (debarment): KNOWN BLOCKED\n"
             "  [WRN] queue:review: 175 candidates pending human review")
    out = _run(project, doctor=known)
    assert out.returncode == 0, out.stdout


def test_a_refused_edition_and_withdrawn_penalties_are_reported(project: Path) -> None:
    out = _run(project, "[WRN] needs-review:x/sai: not recorded, needs a human look")
    assert out.returncode == 1 and "needs-review" in out.stdout
    fake = project / ".venv" / "bin" / "glasshouse"
    fake.write_text(FAKE.replace("exit 0", 'case "$2" in enforcement) echo "  withdrawn by the source: 9";; esac'))
    assert "withdrawn by the source: 9" in _run(project).stdout


def test_a_job_that_never_ends_is_reported_after_two_days(project: Path) -> None:
    ps = project / "bin"
    ps.mkdir()
    (ps / "ps").write_text("#!/bin/sh\necho glasshouse ingest npx\n")
    (ps / "ps").chmod(0o755)
    logs = project / "data" / "routine"
    logs.mkdir(parents=True)
    old = logs / "2026-01-01-000000.log"
    old.touch()

    def run():
        return subprocess.run(["sh", str(project / "scripts" / "routine.sh")], capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{ps}:{os.environ['PATH']}"})
    assert run().returncode == 3
    os.utime(old, (time.time() - 3 * 86400,) * 2)
    out = run()
    assert out.returncode == 1 and "nothing has been captured" in out.stdout
