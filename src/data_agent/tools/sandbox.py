"""A pragmatic sandbox for running untrusted pandas snippets.

Two layers of defense:

1. **Static AST filter** (:func:`validate_code`): rejects imports, dunder
   attribute access, and calls to a denylist of dangerous builtins.
2. **Process isolation** (:func:`run_sandboxed`): the snippet runs in a freshly
   spawned subprocess (``sys.executable``) with CPU / memory ``setrlimit``
   and a wall-clock timeout enforced by the parent.

This is *best-effort* defence-in-depth, **not a hard security boundary**.
A determined attacker can still exhaust resources within the limits or exploit
interpreter bugs. Contain the whole agent (e.g. a container / sandbox VM) when
processing untrusted tenants.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_RUNNER = Path(__file__).with_name("_pandas_runner.py")

# Builtins / names that must not be called from a snippet.
_BLOCKED_NAMES = {
    "eval",
    "exec",
    "open",
    "compile",
    "input",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
    "breakpoint",
    "__import__",
    "__builtins__",
    "__loader__",
    "__spec__",
}

# Modules whose attributes must not be reached through an object.
_BLOCKED_ATTR_ROOTS = {"os", "sys", "subprocess", "shutil", "importlib", "socket", "ctypes"}


class SandboxViolation(ValueError):
    """Raised when a snippet fails the static AST filter."""


class _Visitor(ast.NodeVisitor):
    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        raise SandboxViolation("import statements are not allowed")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        raise SandboxViolation("import statements are not allowed")

    def visit_Global(self, node: ast.Global) -> None:  # noqa: N802
        raise SandboxViolation("global declarations are not allowed")

    def visit_Attribute(self, node: ast.Attribute) -> None:  # noqa: N802
        if node.attr.startswith("__") and node.attr.endswith("__"):
            raise SandboxViolation(f"dunder attribute access is not allowed: {node.attr}")
        if isinstance(node.value, ast.Name) and node.value.id in _BLOCKED_ATTR_ROOTS:
            raise SandboxViolation(f"access to module '{node.value.id}' is not allowed")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if isinstance(node.ctx, ast.Load) and node.id in _BLOCKED_NAMES:
            raise SandboxViolation(f"use of '{node.id}' is not allowed")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        func = node.func
        if isinstance(func, ast.Name) and func.id in _BLOCKED_NAMES:
            raise SandboxViolation(f"call to '{func.id}' is not allowed")
        self.generic_visit(node)


def validate_code(code: str) -> None:
    """Parse ``code`` and reject anything that looks dangerous.

    Raises :class:`SandboxViolation` on rejection and ``SyntaxError`` on
    invalid Python.
    """
    tree = ast.parse(code)
    _Visitor().visit(tree)


def run_sandboxed(
    code: str,
    df,  # pandas.DataFrame, kept untyped to avoid a hard import at module load
    *,
    timeout: float = 15.0,
    mem_mb: int = 2048,
    cpu_seconds: int = 15,
    max_chars: int = 4000,
) -> str:
    """Execute ``code`` against ``df`` in an isolated subprocess.

    The snippet has ``df``, ``pd`` and ``result`` available.  The value of
    ``result`` (or ``df`` when unset) is rendered to text and returned.
    """
    validate_code(code)

    with tempfile.TemporaryDirectory(prefix="da_sandbox_") as tmp:
        tmp_path = Path(tmp)
        in_pkl = tmp_path / "input.pkl"
        code_file = tmp_path / "snippet.py"
        out_json = tmp_path / "result.json"

        df.to_pickle(in_pkl)
        code_file.write_text(code, encoding="utf-8")

        cmd = [
            sys.executable,
            str(_RUNNER),
            str(in_pkl),
            str(code_file),
            str(out_json),
            str(int(mem_mb)),
            str(int(cpu_seconds)),
            str(int(max_chars)),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
        except subprocess.TimeoutExpired:
            return f"Error: snippet exceeded wall-clock timeout of {timeout:g}s."

        if not out_json.exists():
            detail = (proc.stderr or proc.stdout or "").strip()[:2000]
            return f"Error: sandbox process failed (exit {proc.returncode}). {detail}".strip()

        try:
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:  # pragma: no cover - defensive
            return f"Error: could not read sandbox result: {exc}"

        if not payload.get("ok"):
            return f"Error: {payload.get('error', 'unknown error')}"
        return str(payload.get("text", ""))
