"""The long-lived MCP server must follow `engine build` replacing engine.db."""
import os
import sqlite3

from glasshouse import engine_mcp


def _db(path, rows, ledger=False):
    c = sqlite3.connect(path)
    if ledger:
        c.execute("CREATE TABLE institutions (id TEXT, display_name TEXT)")
    else:
        c.execute("CREATE TABLE t (v TEXT)")
        c.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
    c.commit()
    c.close()


def test_reopens_after_atomic_replace(tmp_path):
    eng_path, led_path = tmp_path / "engine.db", tmp_path / "ledger.db"
    _db(eng_path, ["old"])
    _db(led_path, [], ledger=True)
    handle = engine_mcp.EngineHandle(eng_path, led_path)
    assert handle.current().db.execute("SELECT v FROM t").fetchone()[0] == "old"
    new = tmp_path / "engine.db.new"
    _db(new, ["new", "newer"])
    os.replace(new, eng_path)
    rows = handle.current().db.execute("SELECT v FROM t").fetchall()
    assert [r[0] for r in rows] == ["new", "newer"]


def test_unchanged_file_keeps_connection(tmp_path):
    eng_path, led_path = tmp_path / "engine.db", tmp_path / "ledger.db"
    _db(eng_path, ["a"])
    _db(led_path, [], ledger=True)
    handle = engine_mcp.EngineHandle(eng_path, led_path)
    assert handle.current() is handle.current()
