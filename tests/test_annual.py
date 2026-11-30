"""scripts/annual.sh --dry-run: order, locking, and that it executes nothing."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _dry():
    before = (ROOT / "data" / "annual").exists()
    r = subprocess.run([str(ROOT / "scripts" / "annual.sh"), "--dry-run"],
                       capture_output=True, text=True, cwd=ROOT,
                       env={**os.environ, "LOCK": "/nonexistent/lock"}, timeout=60)
    assert r.returncode == 0, r.stderr
    assert (ROOT / "data" / "annual").exists() == before  # nothing created
    return r.stdout.splitlines()


def _first(lines, needle):
    return next(i for i, line in enumerate(lines) if needle in line)


def test_step_order():
    L = _dry()
    order = [_first(L, n) for n in (
        "ingest npx", "glasshouse dedupe", "engine build", "desk verify",
        "screen all --save", "screen diff", "glasshouse.audit", "release --version")]
    assert order == sorted(order)
    assert _first(L, "glasshouse integrity") > _first(L, "glasshouse dedupe")


def test_ledger_writes_are_locked():
    L = _dry()
    for needle in ("ingest npx", "glasshouse dedupe"):
        cmds = [x for x in L if needle in x and x.strip().startswith("+")]
        assert cmds
        assert all("lockf -k /nonexistent/lock" in x for x in cmds), cmds


def test_every_registrant_ingested():
    import yaml
    keys = yaml.safe_load((ROOT / "config" / "institutions.yaml").read_text())["institutions"]
    L = _dry()
    got = [x for x in L if "ingest npx --institution" in x]
    assert len(got) == len(keys)


def test_dry_run_is_default_and_runs_nothing(tmp_path):
    r = subprocess.run([str(ROOT / "scripts" / "annual.sh")], capture_output=True,
                       text=True, cwd=ROOT, env={**os.environ, "LOCK": str(tmp_path / "l")})
    assert r.returncode == 0 and "mode: dry" in r.stdout
    assert not (tmp_path / "l").exists()
