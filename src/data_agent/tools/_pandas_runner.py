"""Subprocess entrypoint for :func:`data_agent.tools.sandbox.run_sandboxed`.

Invoked as::

    python _pandas_runner.py <input.pkl> <snippet.py> <out.json> <mem_mb> <cpu_s> <max_chars>

Loads the pickled DataFrame, applies resource limits, executes the snippet in a
restricted globals dict, and writes a JSON result document.  Never run this with
user-controlled arguments outside of the sandbox helper.
"""

from __future__ import annotations

import json
import sys
import traceback


def _apply_limits(mem_mb: int, cpu_seconds: int) -> None:
    try:
        import resource
    except Exception:  # pragma: no cover - platform without resource
        return
    if cpu_seconds > 0:
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        except (ValueError, OSError):
            pass
    if mem_mb > 0:
        limit = mem_mb * 1024 * 1024
        try:
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass


def main(argv: list[str]) -> int:
    in_pkl, code_file, out_json, mem_mb, cpu_s, max_chars = argv
    _apply_limits(int(mem_mb), int(cpu_s))

    def write(payload: dict) -> None:
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)

    try:
        import pandas as pd

        df = pd.read_pickle(in_pkl)
        code = open(code_file, encoding="utf-8").read()  # noqa: SIM115

        safe_globals = {
            "__builtins__": {
                "len": len,
                "min": min,
                "max": max,
                "sum": sum,
                "abs": abs,
                "round": round,
                "sorted": sorted,
                "range": range,
                "enumerate": enumerate,
                "zip": zip,
                "list": list,
                "dict": dict,
                "tuple": tuple,
                "set": set,
                "str": str,
                "int": int,
                "float": float,
                "bool": bool,
                "print": print,
                "True": True,
                "False": False,
                "None": None,
            },
            "pd": pd,
            "df": df,
            "result": None,
        }

        exec(compile(code, "<snippet>", "exec"), safe_globals)  # noqa: S102

        result = safe_globals.get("result")
        if result is None:
            result = safe_globals.get("df")

        if hasattr(result, "to_string"):
            text = result.to_string(max_rows=100)
        else:
            text = repr(result)

        text = text[: int(max_chars)]
        write({"ok": True, "text": text})
        return 0
    except Exception as exc:  # noqa: BLE001 - surface any error to the caller
        tb = traceback.format_exc(limit=2)
        write({"ok": False, "error": f"{type(exc).__name__}: {exc}\n{tb}"[: int(max_chars)]})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
