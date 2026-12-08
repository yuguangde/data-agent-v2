"""Bundled tools for the ``pandas-profiling`` skill.

Skill tool modules are plain Python files imported by the loader. Any module-level
:class:`~langchain_core.tools.BaseTool` (or a ``TOOLS`` list) is registered when
the skill is activated.
"""

from __future__ import annotations

from langchain_core.tools import tool

from data_agent.tools.pandas_tools import default_frame_store


@tool
def profile_frame(name: str) -> str:
    """Profile a loaded DataFrame: shape, dtypes, missing values, numeric stats.

    Args:
        name: The name the frame was stored under via ``load_csv``.
    """
    frame = default_frame_store.get(name)
    if frame is None:
        available = default_frame_store.names()
        return f"Error: no frame named '{name}'. Loaded frames: {available}"

    lines = [
        f"Frame '{name}': {frame.shape[0]} rows x {frame.shape[1]} columns",
        "",
        "Columns / dtypes:",
        frame.dtypes.to_string(),
        "",
        "Missing values (non-zero only):",
    ]
    missing = frame.isna().sum()
    missing = missing[missing > 0]
    lines.append(missing.to_string() if not missing.empty else "(none)")

    numeric = frame.select_dtypes(include="number")
    lines.append("")
    lines.append("Numeric summary:")
    lines.append(numeric.describe().to_string(max_rows=20) if not numeric.empty else "(no numeric columns)")

    text = "\n".join(lines)
    return text[:4000]


TOOLS = [profile_frame]
