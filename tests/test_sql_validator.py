"""Four-layer SQL validator: parse → validate → repair → emit."""

from __future__ import annotations

import sqlite3

from data_agent.tools.sql_tools import build_sql_tools
from data_agent.tools.sql_validator import (
    APPROVED,
    BLOCKED,
    NEEDS_REVIEW,
    validate_sql,
)


def _rules(report) -> set[str]:
    return {i.rule for i in report.issues}


def _make_db(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(1, "x"), (2, "y")])
    conn.commit()
    conn.close()
    return db


def test_parse_error_blocks():
    report = validate_sql("SELECT FROM")
    assert report.blocked
    assert report.parse_error
    assert report.sql is None


def test_write_statements_blocked():
    for sql in ("INSERT INTO t VALUES (1)", "DELETE FROM t", "DROP TABLE t", "VACUUM"):
        report = validate_sql(sql)
        assert report.verdict == BLOCKED, sql
        assert report.sql is None, sql


def test_stacked_statements_blocked():
    report = validate_sql("SELECT 1; DROP TABLE t")
    assert report.verdict == BLOCKED
    assert "single_statement" in _rules(report)


def test_dangerous_function_blocked():
    report = validate_sql("SELECT load_extension('evil')")
    assert report.verdict == BLOCKED
    assert "dangerous_function" in _rules(report)


def test_missing_limit_is_repaired():
    report = validate_sql("SELECT a FROM t", max_limit=200)
    assert report.verdict == APPROVED
    assert report.repairs == ["added LIMIT 200"]
    assert report.sql is not None and report.sql.endswith("LIMIT 200")


def test_existing_limit_untouched():
    report = validate_sql("SELECT a FROM t LIMIT 5")
    assert report.verdict == APPROVED
    assert report.repairs == []
    assert "LIMIT 5" in report.sql


def test_set_operation_gets_limit():
    report = validate_sql("SELECT a FROM t UNION SELECT a FROM s", max_limit=50)
    assert report.sql.endswith("LIMIT 50")


def test_cartesian_join_warns():
    report = validate_sql("SELECT a FROM t, s LIMIT 5")
    assert report.verdict == NEEDS_REVIEW
    assert "cartesian_join" in _rules(report)


def test_unknown_table_warns_when_catalog_present():
    report = validate_sql("SELECT a FROM missing LIMIT 5", catalog={"t": {"a", "b"}})
    assert report.verdict == NEEDS_REVIEW
    assert "unknown_table" in _rules(report)


def test_cte_is_not_unknown_table():
    sql = "WITH x AS (SELECT 1 AS a) SELECT a FROM x LIMIT 5"
    report = validate_sql(sql, catalog={"t": {"a", "b"}})
    assert "unknown_table" not in _rules(report)


def test_select_star_is_informational():
    report = validate_sql("SELECT * FROM t LIMIT 5")
    assert report.verdict == APPROVED  # LOG does not block or force review
    assert "select_star" in _rules(report)


def test_tool_reports_and_repairs(tmp_path):
    tools = {t.name: t for t in build_sql_tools(_make_db(tmp_path), max_limit=42)}
    out = tools["validate_sql"].invoke({"query": "SELECT * FROM t"})
    assert "approved" in out
    assert "LIMIT 42" in out


def test_tool_blocks_writes(tmp_path):
    tools = {t.name: t for t in build_sql_tools(_make_db(tmp_path), max_limit=42)}
    out = tools["validate_sql"].invoke({"query": "DELETE FROM t"})
    assert "blocked" in out
    assert "withheld" in out
