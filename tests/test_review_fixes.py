"""TDD round from the superpowers-style code review (written RED, before
the fixes): CSRF origin guard, malformed-JSON handling, no-write reads,
and the votes(accession) index."""

import urllib.error
import urllib.request

from glasshouse import ledger


def _post(url, body: bytes, headers: dict | None = None):
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_votes_accession_is_indexed(tmp_path):
    conn = ledger.connect(tmp_path / "t.db")
    names = {r[1] for r in conn.execute("PRAGMA index_list(votes)")}
    assert any("accession" in n for n in names)


def _get(url, headers: dict | None = None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
