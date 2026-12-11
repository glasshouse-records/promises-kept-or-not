"""scripts/routine.sh: the unattended daily capture.

Run in a scratch copy of the project with a fake `glasshouse` that only records
its calls, so the test never touches the network or the real ledger.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAKE = """#!/bin/sh
echo "$*" >> "$(dirname "$0")/../../calls.txt"
case "$1" in doctor) echo "[ok ] fake";; esac
exit 0
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "routine.sh", tmp_path / "scripts" / "routine.sh")
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "glasshouse"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    return tmp_path


def _run(project: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", str(project / "scripts" / "routine.sh")],
                          capture_output=True, text=True, timeout=60)


def test_routine_runs_every_step_when_nothing_else_is_writing(project: Path) -> None:
    out = _run(project)
    assert out.returncode == 0, out.stdout + out.stderr
    calls = (project / "calls.txt").read_text()
    assert "ingest commitments" in calls and "doctor" in calls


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
