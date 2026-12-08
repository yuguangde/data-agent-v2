"""Read-only enforcement for the SQL tools."""

from __future__ import annotations

import sqlite3

from data_agent.tools.sql_tools import build_sql_tools


def _tools(db_path):
    tools = build_sql_tools(db_path, max_limit=200)
    return {t.name: t for t in tools}


def _make_db(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (a INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(1,), (2,), (3,)])
    conn.commit()
    conn.close()
    return db


def test_select_ok(tmp_path):
    run = _tools(_make_db(tmp_path))["run_sql"]
    out = run.invoke({"query": "SELECT * FROM t"})
    assert "3" in out and "Error" not in out


def test_list_and_describe(tmp_path):
    tools = _tools(_make_db(tmp_path))
    assert "t" in tools["list_tables"].invoke({})
    assert "a INTEGER" in tools["describe_table"].invoke({"table": "t"})


def test_insert_rejected(tmp_path):
    run = _tools(_make_db(tmp_path))["run_sql"]
    out = run.invoke({"query": "INSERT INTO t VALUES (4)"})
    assert out.startswith("Error")


def test_drop_rejected(tmp_path):
    run = _tools(_make_db(tmp_path))["run_sql"]
    out = run.invoke({"query": "DROP TABLE t"})
    assert out.startswith("Error")


def test_stacked_statements_rejected(tmp_path):
    run = _tools(_make_db(tmp_path))["run_sql"]
    out = run.invoke({"query": "SELECT 1; DROP TABLE t"})
    assert out.startswith("Error")


def test_limit_clamped(tmp_path):
    tools = {t.name: t for t in build_sql_tools(_make_db(tmp_path), max_limit=5)}
    out = tools["run_sql"].invoke({"query": "SELECT * FROM t", "limit": 9999})
    assert "Error" not in out
