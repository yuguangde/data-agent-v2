"""Read-only SQL tools over a SQLite database.

Defense in depth:
  * the connection is opened with ``mode=ro`` URI **and** ``PRAGMA query_only=ON``;
  * only ``SELECT``/``WITH``/``EXPLAIN``/``PRAGMA`` statements are accepted;
  * a word-boundary denylist rejects mutating keywords;
  * stacked statements (``;`` in the middle) are rejected;
  * a row ``LIMIT`` is appended / clamped.

``validate_sql`` additionally runs a four-layer parse → validate → repair → emit
pipeline (see :mod:`data_agent.tools.sql_validator`) so the LLM can pre-check a
query and receive an auto-repaired, executable version.

All tools return error *strings* instead of raising so the LLM can recover.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from langchain_core.tools import BaseTool, tool
from tabulate import tabulate

from .sql_validator import validate_sql as validate_sql_report

_ALLOWED_START = re.compile(r"^\s*(select|with|explain|pragma)\b", re.IGNORECASE)
_DENY = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|replace|truncate|"
    r"vacuum|reindex|grant|revoke|begin|commit|rollback|writable_schema)\b",
    re.IGNORECASE,
)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    conn.execute("PRAGMA query_only=ON;")
    return conn


def _validate_query(query: str) -> str | None:
    """Return an error message if the query should be rejected, else ``None``."""
    if not query or not query.strip():
        return "Empty query."
    stripped = query.strip().rstrip(";").strip()
    if ";" in stripped:
        return "Only a single statement is allowed."
    if not _ALLOWED_START.match(stripped):
        return "Only SELECT / WITH / EXPLAIN / PRAGMA statements are allowed."
    if _DENY.search(stripped):
        return "Query contains a disallowed (mutating) keyword."
    return None


def _load_catalog(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Return ``{table_or_view: {columns}}`` (lower-cased) for semantic checks."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    catalog: dict[str, set[str]] = {}
    for (name,) in rows:
        safe = name.replace('"', '""')
        info = conn.execute(f'PRAGMA table_info("{safe}")').fetchall()
        catalog[name.lower()] = {row[1].lower() for row in info}
    return catalog


def _format_rows(cursor: sqlite3.Cursor) -> str:
    rows = cursor.fetchall()
    if not rows:
        return "(no rows)"
    columns = [d[0] for d in cursor.description] if cursor.description else []
    if not columns:
        return str(rows)
    return tabulate(rows, headers=columns, tablefmt="github")


def build_sql_tools(db_path: Path, max_limit: int = 200) -> list[BaseTool]:
    """Construct the SQL tools closed over the database path."""

    def _open():
        if not db_path.exists():
            raise FileNotFoundError(
                f"database not found at {db_path}; run scripts/seed_db.py first"
            )
        return _connect(db_path)

    @tool
    def list_tables() -> str:
        """List the tables available in the SQLite database."""
        try:
            conn = _open()
        except Exception as exc:  # noqa: BLE001
            return f"Error: {exc}"
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        finally:
            conn.close()
        names = [r[0] for r in rows]
        return "Tables: " + ", ".join(names) if names else "(no tables)"

    @tool
    def describe_table(table: str) -> str:
        """Describe the columns and types of a table.

        Args:
            table: Exact table name (see ``list_tables``).
        """
        if not _IDENT.match(table):
            return f"Error: invalid table name: {table!r}"
        try:
            conn = _open()
        except Exception as exc:  # noqa: BLE001
            return f"Error: {exc}"
        try:
            info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        finally:
            conn.close()
        if not info:
            return f"Error: table not found: {table}"
        lines = [f"{name} {ctype}" + (" PK" if pk else "") for _, name, ctype, _, _, pk in info]
        return f"Table {table}:\n" + "\n".join(lines)

    @tool
    def run_sql(query: str, limit: int = 100) -> str:
        """Run a single read-only SQL query and return rows as a table.

        Every query first goes through the four-layer validator (parse → rules →
        repair → emit): a ``blocked`` verdict refuses to run, otherwise the
        emitted (possibly repaired / row-limited) SQL is executed.

        Args:
            query: A SELECT / WITH / PRAGMA query. Mutating statements are rejected.
            limit: Max rows to return (clamped to the server maximum).
        """
        error = _validate_query(query)
        if error:
            return f"Error: {error}"
        try:
            effective_limit = max(1, min(int(limit), max_limit))
        except (TypeError, ValueError):
            effective_limit = 100
        try:
            conn = _open()
        except Exception as exc:  # noqa: BLE001
            return f"Error: {exc}"
        try:
            try:
                catalog = _load_catalog(conn)
            except Exception:  # noqa: BLE001 - semantic checks are best-effort
                catalog = None
            report = validate_sql_report(
                query,
                source_dialect="sqlite",
                target_dialect="sqlite",
                max_limit=effective_limit,
                catalog=catalog,
            )
            if report.blocked:
                return f"Error: SQL validation failed.\n{report.render()}"
            final_query = report.sql or query
            cursor = conn.execute(final_query)
            return _format_rows(cursor)
        except Exception as exc:  # noqa: BLE001
            return f"Error: {exc}"
        finally:
            conn.close()

    @tool
    def validate_sql(query: str, dialect: str = "sqlite") -> str:
        """Validate a SQL query through parse → rule-check → repair → emit.

        Enforces read-only safety, flags structural/semantic problems, auto-repairs
        what it can (e.g. adds a missing LIMIT) and returns the final SQL to run
        together with a verdict: approved / needs_review / blocked.

        Args:
            query: The single SQL statement to validate.
            dialect: Input dialect to parse as (default 'sqlite'; output is SQLite).
        """
        catalog = None
        try:
            conn = _open()
        except Exception:  # noqa: BLE001 - still validate when the DB is unavailable
            conn = None
        if conn is not None:
            try:
                catalog = _load_catalog(conn)
            except Exception:  # noqa: BLE001 - semantic checks are best-effort
                catalog = None
            finally:
                conn.close()
        report = validate_sql_report(
            query,
            source_dialect=dialect,
            target_dialect="sqlite",
            max_limit=max_limit,
            catalog=catalog,
        )
        return report.render()

    return [list_tables, describe_table, run_sql, validate_sql]


def schema_summary(db_path: Path) -> str:
    """Return a compact ``table(col type, ...)`` summary for prompting."""
    if not db_path.exists():
        return "(database not seeded)"
    try:
        conn = _connect(db_path)
    except Exception as exc:  # noqa: BLE001
        return f"(database unavailable: {exc})"
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        lines = []
        for t in tables:
            info = conn.execute(f"PRAGMA table_info({t})").fetchall()
            cols = ", ".join(f"{name} {ctype}" for _, name, ctype, _, _, _ in info)
            lines.append(f"- {t}({cols})")
        return "\n".join(lines) if lines else "(no tables)"
    finally:
        conn.close()
