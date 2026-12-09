"""Contribution / attribution tool: math, validation, and lazy registration."""

from __future__ import annotations

import json

from data_agent.tools.contribution_tool import build_contribution_tool, compute_contribution


def _rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("| ") and "---" not in line]


def test_additive_ranks_by_absolute_delta():
    data = [
        {"label": "华东", "cur": 120, "prev": 100},
        {"label": "华南", "cur": 80, "prev": 100},
        {"label": "华北", "cur": 130, "prev": 100},
    ]
    out = compute_contribution("additive", json.dumps(data))

    # prevTotal=300, totalDelta=+30 → period change +10%.
    assert "10.00%" in out
    # 华北 contributed 30/300 = 10%; its share of the change is 100%.
    assert "100.00%" in out
    # Ranked by |change|: 华北 (+30) is #1.
    first = _rows(out)[1]  # [0] is the header row
    assert "华北" in first


def test_multiplicative_lmdi_self_check():
    # revenue = orders × avg price
    data = [
        {"label": "orders", "cur": 110, "prev": 100},
        {"label": "avg_price", "cur": 12, "prev": 10},
    ]
    out = compute_contribution("multiplicative", json.dumps(data))

    assert "LMDI" in out
    # Factor change rates: orders +10%, price +20%.
    assert "10.00%" in out
    assert "20.00%" in out
    # Perfect decomposition → self-check passes.
    assert "✅ 一致" in out


def test_ratio_structure_decomposition():
    data = [
        {"label": "华东", "curNum": 700, "prevNum": 600, "curDen": 110, "prevDen": 100},
        {"label": "华南", "curNum": 290, "prevNum": 300, "curDen": 90, "prevDen": 100},
    ]
    out = compute_contribution("ratio", json.dumps(data))

    assert "波动贡献" in out
    assert "结构贡献" in out
    assert "✅ 一致" in out


def test_multiplicative_rejects_non_positive():
    data = [
        {"label": "orders", "cur": 0, "prev": 100},
        {"label": "price", "cur": 12, "prev": 10},
    ]
    out = compute_contribution("multiplicative", json.dumps(data))
    assert out.startswith("❌")


def test_ratio_rejects_zero_denominator():
    data = [
        {"label": "华东", "curNum": 700, "prevNum": 600, "curDen": 0, "prevDen": 100},
        {"label": "华南", "curNum": 290, "prevNum": 300, "curDen": 90, "prevDen": 100},
    ]
    out = compute_contribution("ratio", json.dumps(data))
    assert out.startswith("❌")


def test_rejects_unknown_type_and_bad_input():
    assert compute_contribution("additive", "").startswith("❌")
    assert compute_contribution("bogus", '[{"label":"a","cur":1,"prev":2}]').startswith("❌")
    assert compute_contribution("additive", "[]").startswith("❌")
    # Malformed JSON is reported, not raised.
    assert compute_contribution("additive", "not json").startswith("❌")


def test_rejects_too_many_points():
    data = [{"label": str(i), "cur": 1, "prev": 1} for i in range(101)]
    out = compute_contribution("additive", json.dumps(data))
    assert out.startswith("❌") and "上限" in out


def test_contribution_registered_as_lazy(build_test_graph):
    # A bare object() satisfies build_deps (the LLM is only used at run time).
    graph, deps = build_test_graph(object(), object())

    resident = {t.name for t in deps.resident_tools}
    assert "contribution" not in resident  # lazy, never resident
    assert deps.tool_catalog.has("contribution")
    assert "contribution" in deps.tools_by_name
    assert "analytics" in deps.tool_catalog.families()

    # Discoverable by an attribution query, and loadable by name.
    found = deps.tools_by_name["search_tools"].invoke({"query": "归因分析 贡献度"})
    assert "contribution" in found
    loaded = deps.tools_by_name["load_tools"].invoke({"names": ["contribution"]})
    assert "contribution" in loaded

    # Executable through the ToolNode-registered tool.
    data = json.dumps([{"label": "华东", "cur": 120, "prev": 100}])
    result = deps.tools_by_name["contribution"].invoke(
        {"type": "additive", "data_json": data}
    )
    assert "贡献度计算" in result


def test_build_contribution_tool_name():
    assert build_contribution_tool().name == "contribution"
