"""Tests never touch the real data folder and never reach the internet."""

import os
import socket
import tempfile

import pytest

os.environ["GLASSHOUSE_DATA_DIR"] = tempfile.mkdtemp(prefix="glasshouse-tests-")

_connect = socket.socket.connect


def _local_only(self, address):
    if self.family != socket.AF_UNIX and address[0] not in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError(f"a test tried to reach {address!r}: use invented data")
    return _connect(self, address)


@pytest.fixture(autouse=True)
def _no_internet(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _local_only)
    from glasshouse.ingest import sec_series
    monkeypatch.setattr(sec_series, "fetch", lambda *a, **k: [])     # the SEC's series files
    from glasshouse import release
    monkeypatch.setattr(release, "unlocked_packages", lambda *a: [])   # tested in test_release_lock
    monkeypatch.setattr(release, "unfit", lambda conn: [])             # tested in test_attack_release
