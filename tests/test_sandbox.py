"""Static filter + subprocess sandbox tests."""

from __future__ import annotations

import pandas as pd
import pytest

from data_agent.tools.sandbox import SandboxViolation, run_sandboxed, validate_code


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "from os import path",
        "eval('1')",
        "open('/etc/passwd')",
        "__import__('os')",
        "df.__class__",
        "os.system('id')",
    ],
)
def test_validate_rejects(code):
    with pytest.raises(SandboxViolation):
        validate_code(code)


def test_validate_allows_benign_pandas():
    validate_code("result = df.groupby('a', as_index=False)['x'].sum()")


def test_run_sandboxed_computes():
    df = pd.DataFrame({"x": [1, 2, 3]})
    out = run_sandboxed("result = df['x'].sum()", df, timeout=30)
    assert "6" in out


def test_run_sandboxed_rejects_import():
    df = pd.DataFrame({"x": [1]})
    with pytest.raises(SandboxViolation):
        run_sandboxed("import os\nresult = os.getcwd()", df, timeout=30)
