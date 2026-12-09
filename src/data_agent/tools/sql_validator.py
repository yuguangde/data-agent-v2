"""Four-layer SQL validator: parse → validate → repair → emit.

The validator is deliberately *advisory and non-throwing*: every entry point
returns a :class:`ValidationReport` so callers (notably the LLM executor) can
recover from bad SQL instead of crashing a turn.

Layers
------
1. Parse    – SQL is parsed into a dialect-agnostic sqlglot AST. A parse
              failure is reported so the caller can regenerate the query.
2. Validate – safety / structural / semantic rules run against the AST and
              produce issues with one of three severities:
              ``BLOCK`` (must not run), ``WARN`` (runnable but flagged) or
              ``LOG`` (informational only).
3. Repair   – auto-fixable warnings are rewritten directly in the AST (a
              missing row ``LIMIT``) and the result is re-checked.
4. Emit     – the (possibly repaired) AST is rendered back to the target
              dialect together with a final verdict:
              ``approved`` / ``needs_review`` / ``blocked``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

# ParseError messages underline the offending token with ANSI escapes; strip them
# so the report stays plain text for the LLM.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

BLOCK = "BLOCK"
WARN = "WARN"
LOG = "LOG"

APPROVED = "approved"
NEEDS_REVIEW = "needs_review"
BLOCKED = "blocked"


def _expr_types(*names: str) -> tuple[type[exp.Expression], ...]:
    """Collect sqlglot expression classes that exist in the installed version."""
    return tuple(getattr(exp, n) for n in names if hasattr(exp, n))


# Top-level statements we can analyze as read-only queries.
_READ_ROOTS = _expr_types("Select", "Union", "Except", "Intersect")
# Any occurrence of these inside a read statement ⇒ unsafe.
_MUTATING = _expr_types(
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Drop",
    "Create",
    "Alter",
    "TruncateTable",
    "Attach",
    "Detach",
    "Set",
    "Use",
    "Grant",
    "Revoke",
)
# SQLite functions that touch the filesystem or execute arbitrary code.
_DANGEROUS_FUNCS = frozenset(
    {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "eval"}
)


@dataclass
class Issue:
    layer: str
    rule: str
    severity: str
    message: str

    @property
    def blocking(self) -> bool:
        return self.severity == BLOCK

    def render(self) -> str:
        return f"[{self.severity}] {self.layer}/{self.rule}: {self.message}"


@dataclass
class ValidationReport:
    verdict: str
    dialect: str
    parse_error: str | None = None
    issues: list[Issue] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)
    sql: str | None = None

    @property
    def blocked(self) -> bool:
        return self.verdict == BLOCKED

    def render(self) -> str:
        lines = [f"SQL validation: {self.verdict} (dialect: {self.dialect})"]
        if self.parse_error:
            lines.append("  Layer 1 parse: FAILED")
            lines.append(f"    {self.parse_error}")
            lines.append("  No SQL emitted; regenerate the query.")
            return "\n".join(lines)
        lines.append("  Layer 1 parse: OK")
        if self.issues:
            lines.append(f"  Layer 2/3 issues ({len(self.issues)}):")
            lines.extend(f"    - {i.render()}" for i in self.issues)
        else:
            lines.append("  Layer 2/3 issues: none")
        if self.repairs:
            lines.append(f"  Layer 3 repairs ({len(self.repairs)}):")
            lines.extend(f"    - {r}" for r in self.repairs)
        if self.sql is not None:
            lines.append("  Layer 4 emit:")
            lines.append("    " + self.sql.replace("\n", "\n    "))
        else:
            lines.append("  Layer 4 emit: withheld (blocked)")
        return "\n".join(lines)


def _snippet(text: str, width: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


def _has_limit(statement: exp.Expression) -> bool:
    """True when the statement's outermost query already carries a LIMIT."""
    return statement.args.get("limit") is not None


def _check(statement: exp.Expression, catalog: dict[str, set[str]] | None) -> list[Issue]:
    """Layer 2: run every rule against ``statement`` and collect issues."""
    issues: list[Issue] = []

    # -- safety: no mutating nodes may hide inside a read statement.
    if _MUTATING:
        mutated = {type(m).__name__ for m in statement.find_all(_MUTATING)}
        if mutated:
            issues.append(
                Issue(
                    "safety",
                    "read_only",
                    BLOCK,
                    f"contains a mutating statement node: {', '.join(sorted(mutated))}",
                )
            )

    # -- safety: filesystem / code-exec functions.
    dangerous = sorted(
        {
            fn.name.lower()
            for fn in statement.find_all(exp.Anonymous)
            if fn.name and fn.name.lower() in _DANGEROUS_FUNCS
        }
    )
    if dangerous:
        issues.append(
            Issue(
                "safety",
                "dangerous_function",
                BLOCK,
                f"uses a disallowed function: {', '.join(dangerous)}",
            )
        )

    # -- structural: unbounded result set (auto-fixable).
    if not _has_limit(statement):
        issues.append(Issue("structural", "no_limit", WARN, "query has no row LIMIT"))

    # -- structural: join without a condition ⇒ cartesian product.
    for join in statement.find_all(exp.Join):
        kind = (join.args.get("kind") or "").upper()
        on_expr = join.args.get("on")
        # sqlglot normalizes a bare ``JOIN s`` to ``ON TRUE``; treat that as no
        # condition since it is still a cartesian product.
        predicate = bool(join.args.get("using")) or (
            on_expr is not None and not (isinstance(on_expr, exp.Boolean) and on_expr.this is True)
        )
        if kind == "CROSS" or (not predicate and kind in ("", "INNER")):
            issues.append(
                Issue(
                    "structural",
                    "cartesian_join",
                    WARN,
                    "join without a condition may produce a cartesian product",
                )
            )
            break

    # -- structural: SELECT * (informational).
    if any(True for _ in statement.find_all(exp.Star)):
        issues.append(
            Issue(
                "structural",
                "select_star",
                LOG,
                "SELECT * returns every column; consider listing columns explicitly",
            )
        )

    # -- semantic: referenced tables that are absent from the catalog.
    if catalog:
        cte_names = {c.alias.lower() for c in statement.find_all(exp.CTE) if c.alias}
        unknown = sorted(
            {
                t.name.lower()
                for t in statement.find_all(exp.Table)
                if t.name and t.name.lower() not in cte_names and t.name.lower() not in catalog
            }
        )
        if unknown:
            issues.append(
                Issue("semantic", "unknown_table", WARN, f"unknown table(s): {', '.join(unknown)}")
            )

    return issues


def validate_sql(
    sql: str,
    *,
    source_dialect: str = "sqlite",
    target_dialect: str = "sqlite",
    max_limit: int = 200,
    catalog: dict[str, set[str]] | None = None,
) -> ValidationReport:
    """Run the full parse → validate → repair → emit pipeline on ``sql``.

    Args:
        sql: The candidate statement (a single read-only query is expected).
        source_dialect: Dialect to parse the input as.
        target_dialect: Dialect to emit the rewritten SQL in.
        max_limit: Row cap injected when a query lacks a ``LIMIT``.
        catalog: Optional ``{table: {columns}}`` (lower-cased) used for
            best-effort semantic checks such as unknown tables.
    """
    # ------------------------------------------------------------------ Layer 1
    text = (sql or "").strip()
    if not text:
        return ValidationReport(verdict=BLOCKED, dialect=target_dialect, parse_error="Empty query.")
    try:
        statements = [s for s in sqlglot.parse(text, read=source_dialect) if s is not None]
    except ParseError as exc:
        return ValidationReport(
            verdict=BLOCKED, dialect=target_dialect, parse_error=_ANSI_RE.sub("", str(exc))
        )
    except Exception as exc:  # noqa: BLE001 - unknown dialect etc.
        return ValidationReport(
            verdict=BLOCKED,
            dialect=target_dialect,
            parse_error=f"{type(exc).__name__}: {exc}",
        )
    if not statements:
        return ValidationReport(verdict=BLOCKED, dialect=target_dialect, parse_error="Empty query.")

    if len(statements) > 1:
        return ValidationReport(
            verdict=BLOCKED,
            dialect=target_dialect,
            issues=[
                Issue(
                    "safety",
                    "single_statement",
                    BLOCK,
                    f"{len(statements)} statements found; only one is allowed",
                )
            ],
        )

    statement = statements[0]

    # Read-only statements sqlglot cannot turn into a structured AST: pass the
    # original text through so common EXPLAIN / PRAGMA probes still validate.
    if isinstance(statement, exp.Pragma):
        issue = Issue("safety", "pragma", WARN, "PRAGMA is not analyzed structurally")
        return ValidationReport(
            verdict=NEEDS_REVIEW, dialect=target_dialect, issues=[issue], sql=text
        )
    if isinstance(statement, exp.Command):
        if text.lower().startswith("explain"):
            issue = Issue("safety", "explain", WARN, "EXPLAIN could not be parsed; passed through")
            return ValidationReport(
                verdict=NEEDS_REVIEW, dialect=target_dialect, issues=[issue], sql=text
            )
        return ValidationReport(
            verdict=BLOCKED,
            dialect=target_dialect,
            issues=[
                Issue(
                    "safety",
                    "unsupported",
                    BLOCK,
                    f"unsupported or unrecognized statement: {_snippet(text)}",
                )
            ],
        )

    if not isinstance(statement, _READ_ROOTS):
        return ValidationReport(
            verdict=BLOCKED,
            dialect=target_dialect,
            issues=[
                Issue(
                    "safety",
                    "read_only",
                    BLOCK,
                    "only read-only SELECT/WITH/set queries are allowed "
                    f"(got {type(statement).__name__})",
                )
            ],
        )

    # ------------------------------------------------------------------ Layer 2
    issues = _check(statement, catalog)
    if any(i.blocking for i in issues):
        return ValidationReport(verdict=BLOCKED, dialect=target_dialect, issues=issues)

    # ------------------------------------------------------------------ Layer 3
    repairs: list[str] = []
    repaired = statement
    if any(i.rule == "no_limit" for i in issues):
        repaired = repaired.limit(max_limit)
        repairs.append(f"added LIMIT {max_limit}")
    final_issues = _check(repaired, catalog)
    for repair in repairs:
        final_issues.append(Issue("repair", "auto_fix", LOG, repair))

    # ------------------------------------------------------------------ Layer 4
    has_warn = any(i.severity == WARN for i in final_issues)
    return ValidationReport(
        verdict=NEEDS_REVIEW if has_warn else APPROVED,
        dialect=target_dialect,
        issues=final_issues,
        repairs=repairs,
        sql=repaired.sql(dialect=target_dialect),
    )


__all__ = [
    "APPROVED",
    "BLOCK",
    "BLOCKED",
    "LOG",
    "NEEDS_REVIEW",
    "WARN",
    "Issue",
    "ValidationReport",
    "validate_sql",
]
