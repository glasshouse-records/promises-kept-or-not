"""An engine build must refuse to run when archived policy files are missing.

Regression (2026-12-05): `engine build` run from a directory other than the
repository root resolved every `content_path` (stored relative, e.g.
`data/commitments/...`) against the wrong place, read no policy text at all,
and still reported success with policy_sentences = 0. Every policy tool would
then have answered as if no manager had any wording on file.

A row with an EMPTY content_path (a ledger restored from a release bundle,
which ships no policy text) is legitimate and must still build.
"""

from __future__ import annotations

import pytest

from glasshouse import engine, ledger


def _ledger(tmp_path, content_path: str):
    led = tmp_path / "ledger.db"
    c = ledger.connect(led)
    c.execute("INSERT INTO institutions (id, display_name) VALUES ('alpha','Alpha')")
    c.execute("INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, sha256,"
              " content_path, content_type, size_bytes, wayback_timestamp, text_sha256) VALUES"
              " ('alpha','policy','https://alpha.example/p.html','2026-01-01','sha0',?,"
              " 'text/html',1,'20240101000000','t0')", (content_path,))
    c.commit()
    c.close()
    return led


def test_missing_policy_file_stops_the_build_and_keeps_the_old_engine(tmp_path):
    out = tmp_path / "engine.db"
    out.write_bytes(b"previous good engine")
    led = _ledger(tmp_path, "data/commitments/alpha/policy__20240101__abcd.html")
    with pytest.raises(engine.EngineBuildError, match="1 of 1 .*missing"):
        engine.build(led, out, institutions={})
    assert out.read_bytes() == b"previous good engine"
    assert not out.with_suffix(".building").exists()


def test_restored_ledger_without_policy_files_still_builds(tmp_path):
    out = tmp_path / "engine.db"
    stats = engine.build(_ledger(tmp_path, ""), out, institutions={})
    assert out.exists() and stats["policy_sentences"] == 0


def test_present_policy_file_builds(tmp_path):
    f = tmp_path / "p.html"
    f.write_text("<html><body><p>" + "We vote for climate disclosure. " * 10 + "</p></body></html>")
    stats = engine.build(_ledger(tmp_path, str(f)), tmp_path / "engine.db", institutions={})
    assert stats["policy_sentences"] > 0


def test_cli_reports_a_refused_build_as_an_error_not_a_crash(monkeypatch, capsys):
    from glasshouse import cli

    def refuse(*a, **k):
        raise engine.EngineBuildError("3 of 3 archived policy files are missing")
    monkeypatch.setattr(engine, "build", refuse)
    assert cli.cmd_engine(None) == 1
    assert "engine build refused: 3 of 3" in capsys.readouterr().err
