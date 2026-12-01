"""The static explorer ships only the allowed small parquet files and pins DuckDB-WASM."""
import re

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from glasshouse import explorer


def _release(tmp_path, extra=("votes", "director_decisions", "holdings")):
    facts = tmp_path / "rel" / "facts"
    facts.mkdir(parents=True)
    for name in (*explorer.ALLOWED_TABLES, *extra):
        pq.write_table(pa.table({"x": [1, 2, 3]}), facts / f"{name}.parquet")
    return tmp_path / "rel"


def test_copies_only_allowed_files(tmp_path):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    names = {p.name for p in out.iterdir()}
    assert names == {f"{t}.parquet" for t in explorer.ALLOWED_TABLES} | {"index.html"}
    for banned in ("votes", "director_decisions"):
        assert not (out / f"{banned}.parquet").exists()


def test_stale_unlisted_parquet_is_removed(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    pq.write_table(pa.table({"x": [1]}), out / "votes.parquet")
    explorer.build(_release(tmp_path), out)
    assert not (out / "votes.parquet").exists()


def test_every_shipped_file_under_cap(tmp_path, monkeypatch):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    assert all(p.stat().st_size < explorer.MAX_BYTES for p in out.iterdir())
    monkeypatch.setattr(explorer, "MAX_BYTES", 10)
    with pytest.raises(explorer.ExplorerBuildError, match="cap"):
        explorer.build(_release(tmp_path / "b"), tmp_path / "out2")


def test_missing_table_fails(tmp_path):
    rel = _release(tmp_path)
    (rel / "facts" / "filings.parquet").unlink()
    with pytest.raises(explorer.ExplorerBuildError, match="missing"):
        explorer.build(rel, tmp_path / "out")


def test_pins_exact_duckdb_wasm_version(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    m = re.search(r"cdn\.jsdelivr\.net/npm/@duckdb/duckdb-wasm@(\d+\.\d+\.\d+)/", html)
    assert m and m.group(1) == explorer.DUCKDB_WASM_VERSION
    assert "@latest" not in html and "@@" not in html


def test_page_references_every_shipped_parquet_and_no_other(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    referenced = set(re.findall(r'"([a-z_]+\.parquet)"', html))
    assert referenced == {f"{t}.parquet" for t in explorer.ALLOWED_TABLES}
    assert "votes.parquet" not in html and "director_decisions" not in html


def test_page_carries_caveats_and_doi(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    assert explorer.current_doi() in html
    assert "KNOWN-GAPS.md" in html and "not a finding" in html and "line-weighted" in html


def _html(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    return (tmp_path / "out" / "index.html").read_text()


def test_catch_all_keys_come_from_engine_and_are_labelled(tmp_path):
    from glasshouse import engine
    html = _html(tmp_path)
    m = re.search(r"const CATCH_ALL = (\[.*?\]);", html)
    assert m, "page must embed the catch-all list"
    import json
    keys = set(json.loads(m.group(1)))
    assert keys >= set(engine.CATCH_ALL) | {engine.UNDATED}
    assert "not comparable with any policy" in html
    assert "no policy applies" in html


def test_institution_list_covers_pay_only_institutions(tmp_path):
    html = _html(tmp_path)
    assert "FROM pay_decisions" in html or "FROM pay " in html
    assert "only say-on-pay votes on file" in html


def test_inline_favicon(tmp_path):
    html = _html(tmp_path)
    assert re.search(r'<link rel="icon" href="data:image/svg\+xml', html)


def test_explorer_cites_the_doi_in_citation_cff():
    """The explorer must cite the release CITATION.cff names, not a stale constant."""
    import re
    from pathlib import Path

    from glasshouse import explorer
    cff = (Path(__file__).resolve().parents[1] / "CITATION.cff").read_text()
    doi = re.search(r"^doi:\s*(\S+)", cff, re.M).group(1)
    assert explorer.current_doi() == doi
