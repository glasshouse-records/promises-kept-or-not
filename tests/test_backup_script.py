"""scripts/backup.sh must capture everything irreplaceable, verify it, and
copy it off-machine intact — and must never be the thing that loses data."""

import hashlib
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "backup.sh"
pytestmark = pytest.mark.skipif(not shutil.which("sqlite3"), reason="needs sqlite3 CLI")


def _fixture(tmp_path):
    data = tmp_path / "data"
    (data / "commitments" / "blackrock").mkdir(parents=True)
    for i in range(3):
        (data / "commitments" / "blackrock" / f"v{i}.pdf").write_bytes(b"%PDF " + bytes([i]))
    db = sqlite3.connect(data / "glasshouse.db")
    db.executescript("""
        CREATE TABLE findings (id INTEGER PRIMARY KEY, reviewer_note TEXT);
        INSERT INTO findings (reviewer_note) VALUES ('checked against N-PX by hand');
        CREATE TABLE commitments (id INTEGER PRIMARY KEY, content_path TEXT, sha256 TEXT);
        CREATE TABLE votes (id INTEGER PRIMARY KEY, how_voted TEXT);
        INSERT INTO votes (how_voted) VALUES ('FOR');
    """)
    db.execute("INSERT INTO commitments (content_path, sha256) VALUES (?,?)",
               ("data/commitments/blackrock/v0.pdf", hashlib.sha256(b"%PDF \x00").hexdigest()))
    db.commit()
    db.close()
    return data


def _run(data, *args):
    return subprocess.run(["bash", str(SCRIPT), *args], env={"GLASSHOUSE_DATA_DIR": str(data),
                          "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"},
                          capture_output=True, text=True)


def test_backup_captures_the_irreplaceable_and_skips_the_refetchable(tmp_path):
    data = _fixture(tmp_path)
    r = _run(data)
    assert r.returncode == 0, r.stderr
    out = data / "backups"
    dump = next(out.glob("ledger-irreplaceable-*.sql.gz"))
    sql = subprocess.run(["gunzip", "-c", str(dump)], capture_output=True, text=True).stdout
    assert "checked against N-PX by hand" in sql       # human decisions kept
    assert "CREATE TABLE votes" not in sql             # re-downloadable bulk left out
    arch = next(out.glob("commitments-*.tgz"))
    listing = subprocess.run(["tar", "-tzf", str(arch)], capture_output=True, text=True).stdout
    assert listing.count(".pdf") == 3
    # Read-only on its inputs.
    assert len(list((data / "commitments").rglob("*.pdf"))) == 3


def test_offsite_copy_is_verified_and_a_missing_drive_fails_loudly(tmp_path):
    data = _fixture(tmp_path)
    dest = tmp_path / "usb"
    dest.mkdir()
    r = _run(data, str(dest))
    assert r.returncode == 0, r.stderr
    assert "copied and verified" in r.stdout
    assert len(list((dest / "glasshouse-backup").iterdir())) == 3   # archive, dump, sums
    r = _run(data, str(tmp_path / "not-mounted"))
    assert r.returncode != 0 and "not a directory" in r.stderr


def test_a_policy_file_the_ledger_names_but_nobody_has_fails_the_backup(tmp_path):
    data = _fixture(tmp_path)
    (data / "commitments" / "blackrock" / "v0.pdf").unlink()
    r = _run(data)
    assert r.returncode != 0 and "missing policy file" in r.stderr and "v0.pdf" in r.stderr


def test_a_cleanly_closed_ledger_can_be_backed_up_and_restored(tmp_path):
    data = _fixture(tmp_path)
    db = sqlite3.connect(data / "glasshouse.db")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("INSERT INTO findings (reviewer_note) VALUES ('second')")
    db.commit()
    db.close()
    assert not (data / "glasshouse.db-wal").exists()
    r = _run(data)
    assert r.returncode == 0, r.stderr
    dump = next((data / "backups").glob("*.sql.gz"))
    back = sqlite3.connect(":memory:")
    back.executescript(subprocess.run(["gunzip", "-c", str(dump)], capture_output=True,
                                      text=True).stdout)
    assert back.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 2


def test_a_copy_on_the_same_disk_does_not_count_as_off_machine(tmp_path):
    data = _fixture(tmp_path)
    (tmp_path / "usb").mkdir()
    r = _run(data, str(tmp_path / "usb"))
    assert "SAME DISK" in r.stdout and not (data / "backups" / "off-machine.txt").exists()
