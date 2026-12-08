"""Pandas / CSV analysis tools backed by an in-memory frame store + sandbox."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from langchain_core.tools import BaseTool, tool

from .sandbox import SandboxViolation, run_sandboxed


@dataclass
class FrameStore:
    """Holds loaded DataFrames by a user-facing name.

    A single shared store is used for this build; per-thread isolation is a
    known limitation (see README / plan "Frame store isolation").
    """

    _frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def put(self, name: str, frame: pd.DataFrame) -> None:
        with self._lock:
            self._frames[name] = frame

    def get(self, name: str) -> pd.DataFrame | None:
        with self._lock:
            return self._frames.get(name)

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._frames)


# Shared singleton so both the built-in pandas tools and skill-bundled tools
# (e.g. pandas-profiling) see the same loaded frames.
default_frame_store = FrameStore()


def _safe_resolve(uploads_dir: Path, rel: str) -> Path:
    """Resolve ``rel`` under ``uploads_dir``, rejecting path traversal."""
    candidate = (uploads_dir / rel).resolve()
    base = uploads_dir.resolve()
    if candidate != base and base not in candidate.parents:
        raise ValueError(f"path escapes uploads dir: {rel}")
    return candidate


def build_pandas_tools(uploads_dir: Path, store: FrameStore) -> list[BaseTool]:
    """Construct the pandas tools closed over the uploads dir and frame store."""

    @tool
    def load_csv(path: str, name: str = "") -> str:
        """Load a CSV file from the uploads directory into the analysis store.

        Args:
            path: Relative path under the uploads directory, e.g. ``sales.csv``.
            name: Optional name to store the frame under (defaults to the file stem).
        """
        try:
            full = _safe_resolve(uploads_dir, path)
        except ValueError as exc:
            return f"Error: {exc}"
        if not full.is_file():
            available = [p.name for p in uploads_dir.glob("*.csv")] if uploads_dir.is_dir() else []
            return f"Error: file not found: {path}. Available CSVs: {available}"
        try:
            frame = pd.read_csv(full)
        except Exception as exc:  # noqa: BLE001
            return f"Error reading CSV: {exc}"
        key = name or full.stem
        store.put(key, frame)
        cols = ", ".join(map(str, frame.columns))
        preview = frame.head(5).to_string(max_rows=5)
        return (
            f"Loaded '{path}' as '{key}': {frame.shape[0]} rows x {frame.shape[1]} cols.\n"
            f"Columns: {cols}\nPreview:\n{preview}"
        )

    @tool
    def run_pandas(name: str, code: str) -> str:
        """Run a pandas snippet against a loaded frame.

        ``df`` (the frame), ``pd`` (pandas) and ``result`` are available.
        Assign the final object/DataFrame/Series to ``result``. Imports are not
        allowed; use pandas methods only.

        Args:
            name: Name the frame was stored under via ``load_csv``.
            code: Python snippet, e.g. ``result = df.groupby("month")["total"].sum()``.
        """
        frame = store.get(name)
        if frame is None:
            return f"Error: no frame named '{name}'. Loaded frames: {store.names()}"
        try:
            return run_sandboxed(code, frame)
        except SandboxViolation as exc:
            return f"Error: rejected by sandbox: {exc}"
        except SyntaxError as exc:
            return f"Error: syntax error in snippet: {exc}"

    return [load_csv, run_pandas]
