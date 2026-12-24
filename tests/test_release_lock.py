"""A release is built only with the locked package versions."""

import importlib
from importlib import metadata

import pytest

from glasshouse import ledger, release


def _real_check():
    return importlib.util.module_from_spec(release.__spec__), release.__spec__


def test_other_versions_than_the_locked_ones_are_named(tmp_path):
    mod, spec = _real_check()
    spec.loader.exec_module(mod)
    have = metadata.version("lxml")
    lock = tmp_path / "ci.txt"
    lock.write_text(f"lxml=={have} \\\n    --hash=sha256:00\nnot-installed-here==1.0 \\\n")
    assert mod.unlocked_packages(lock) == []
    lock.write_text("lxml==0.0.1 \\\n    --hash=sha256:00\n")
    assert mod.unlocked_packages(lock) == [f"lxml {have} (locked: 0.0.1)"]
    text = mod.LOCK.read_text()
    assert "pyarrow==" in text and "lxml==" in text and "pypdf==" in text


def test_a_release_is_refused_with_other_packages(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "unlocked_packages", lambda *a: ["lxml 1 (locked: 2)"])
    conn = ledger.connect(tmp_path / "ledger.db")
    with pytest.raises(release.UnlockedPackagesError, match="lxml 1"):
        release.build_release(conn, root=tmp_path / "out", version="2026-01-01")
    assert not (tmp_path / "out").exists()
