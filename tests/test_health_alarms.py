"""The health check must say when the chores stop (audit 2026-12-23)."""

import hashlib
from datetime import date, timedelta

import pytest

from glasshouse import cli, doctor, ledger

TODAY = date(2026, 12, 24)


@pytest.fixture
def conn(tmp_path):
    return ledger.connect(tmp_path / "l.db")


def _attempts(conn, days_ago):
    conn.executemany("INSERT INTO capture_attempts (institution_id, doc_label, url, attempted_at, "
                     "outcome) VALUES ('m','p','u',?,'unchanged')",
                     [((TODAY - timedelta(days=d)).isoformat() + "T06:00:00",) for d in days_ago])


def test_days_without_a_capture_are_counted(conn):
    _attempts(conn, [d for d in range(1, 30) if d not in (2, 5, 6)])
    assert doctor.missed_days(conn, TODAY) == ["2026-12-18", "2026-12-19", "2026-12-22"]


def test_days_before_the_first_capture_are_not_missed(conn):
    _attempts(conn, [1, 2, 3])
    assert doctor.missed_days(conn, TODAY) == []


def test_old_or_missing_backups_are_an_error(tmp_path):
    b = tmp_path / "backups"
    b.mkdir()
    assert [ok for _, ok, _ in doctor.backup_health(TODAY, tmp_path)] == [False, False]
    (b / "a.tgz").write_text("x")
    sums = hashlib.sha256(b"x").hexdigest() + "  a.tgz\n"
    (b / "SHA256SUMS-2026-12-04").write_text(sums)
    assert [ok for _, ok, _ in doctor.backup_health(TODAY, tmp_path)] == [False, False]
    (b / "SHA256SUMS-2026-12-20").write_text(sums)
    (b / "off-machine.txt").write_text("2026-12-01 /Volumes/x\n")
    assert [ok for _, ok, _ in doctor.backup_health(TODAY, tmp_path)] == [True, True]


@pytest.mark.parametrize("command", ["integrity", "doctor", "dedupe"])
def test_a_check_in_the_wrong_folder_fails_and_creates_nothing(tmp_path, monkeypatch, command):
    monkeypatch.setattr(ledger, "DB_PATH", tmp_path / "data" / "glasshouse.db")
    with pytest.raises(SystemExit, match="no ledger"):
        cli.main([command])
    assert not (tmp_path / "data").exists()
