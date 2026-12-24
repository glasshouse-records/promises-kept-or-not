"""The guard that keeps the owner's name out of the public repository."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/push_guard.py"
spec = importlib.util.spec_from_file_location("push_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

SECRET = "Quillon Zebrafinch"                      # invented


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "TZ": "UTC", "GIT_AUTHOR_NAME": "Glasshouse",
            "GIT_AUTHOR_EMAIL": "x@example.invalid", "GIT_COMMITTER_NAME": "Glasshouse",
            "GIT_COMMITTER_EMAIL": "x@example.invalid"}
    monkeypatch.setattr(os, "environ", env)
    work, remote = tmp_path / "work", tmp_path / "remote.git"

    def run(*args, **kw):
        return subprocess.run(args, cwd=work, env=kw.pop("env", env), capture_output=True, text=True,
                              **kw)
    work.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env=env)
    run("git", "init", "-q", "-b", "main", check=True)
    run("git", "remote", "add", "origin", str(remote), check=True)
    (work / "scripts").mkdir()
    (work / "scripts/push_guard.py").write_text(SCRIPT.read_text())
    run(sys.executable, "scripts/push_guard.py", "install", check=True)
    (work / ".git/private-words").write_text(f"{SECRET}\nzebrafinch-dev\n")
    run("git", "add", ".", check=True)
    run("git", "commit", "-qm", "start", check=True)
    first = run("git", "push", "-q", "origin", "main")
    assert first.returncode == 0, first.stderr                   # an innocent push goes through
    return work, run, env


def _commit(run, message="work", env=None):
    run("git", "add", "-A", check=True)
    run("git", "commit", "-qm", message, check=True, **({"env": env} if env else {}))


@pytest.mark.parametrize("where", ["first line of a long file", "binary", "utf-16", "file name",
                                   "message", "author", "separated", "deleted again", "zone"])
def test_the_name_never_leaves(repo, where):
    work, run, env = repo
    text, message, use = "harmless", "work", None
    data = {"first line of a long file": (SECRET + "\n" + "x\n" * 300_000).encode(),
            "binary": b"\x00\xff" + SECRET.encode() + b"\x00", "utf-16": SECRET.encode("utf-16"),
            "separated": b"/Users/quillon_zebrafinch/x", "deleted again": SECRET.upper().encode()
            }.get(where, text.encode())
    name = "zebrafinch-dev.txt" if where == "file name" else "notes.bin"
    if where == "message":
        message = f"thanks to {SECRET}"
    if where == "author":
        use = env | {"GIT_AUTHOR_NAME": SECRET}
    if where == "zone":
        use = env | {"TZ": "Europe/Zurich"}
    (work / name).write_bytes(data)
    _commit(run, message, use)
    if where == "deleted again":
        (work / name).unlink()
        _commit(run, "tidy")
    r = run("git", "push", "origin", "main")
    assert r.returncode != 0 and "Nothing was sent" in r.stderr
    assert "ebrafinch" not in r.stderr                            # and the refusal does not repeat it


def test_branch_and_tag_are_checked(repo):
    work, run, _ = repo
    run("git", "branch", "zebrafinch-dev", check=True)
    assert run("git", "push", "origin", "zebrafinch-dev").returncode != 0
    run("git", "tag", "-a", "v1", "-m", f"by {SECRET}", check=True)
    assert run("git", "push", "origin", "v1").returncode != 0
    run("git", "tag", "-a", "v2", "-m", "a release", check=True)
    ok = run("git", "push", "origin", "v2")
    assert ok.returncode == 0, ok.stderr


def test_a_guard_that_cannot_run_refuses(repo):
    work, run, _ = repo
    (work / "scripts/push_guard.py").write_text("raise SystemExit(3)\n")
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0
    (work / "scripts/push_guard.py").unlink()
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


def test_ordinary_work_is_not_stopped(repo):
    work, run, _ = repo
    (work / "names.csv").write_text("LOCKHEED MARTIN CORP\nJane Quill\nFinch & Co\n")
    _commit(run)
    r = run("git", "push", "origin", "main")
    assert r.returncode == 0, r.stderr
