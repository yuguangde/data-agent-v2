"""Contribution / attribution operator (a lazy, on-demand analysis tool).

Python port of the dodo-agentx Java ``ContributionTool``. Given a set of
"current vs previous" values per object and a metric type, it computes how much
each dimension / factor contributed to the metric's total change, ranks them,
and returns a Markdown table plus a self-check. Algorithms align with Alibaba
ICBU 象数 anomaly attribution:

* ``additive`` — additive metric split by dimension (e.g. revenue by region):
  contribution = (cur - prev) / previous total.
* ``multiplicative`` — chain metric split by factors (e.g. revenue = orders ×
  avg price): LMDI log-mean decomposition; factor contribution =
  log-mean weight × ln(cur / prev).
* ``ratio`` — ratio metric split by dimension (e.g. AOV = revenue ÷ customers):
  symmetric shift-share structure decomposition; fluctuation contribution =
  (rate change) × average weight, structure contribution = (weight change) ×
  average rate.

This tool only *computes* contribution: it does not query data and does not know
the business breakdown. The model obtains the two-period figures (e.g. via
``run_sql``) and passes them in. LMDI's perfect-decomposition property (factor
contributions sum to the total change) is used as a self-check; a deviation
beyond tolerance is flagged.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from langchain_core.tools import BaseTool, tool

# Max objects handled in one call.
MAX_POINTS = 100
# Allowed deviation of the self-check, as a fraction of the total change.
CHECK_TOLERANCE = 0.001

_DESCRIPTION = (
    "贡献度计算工具（归因分析用）。输入一组「维度值/因子的本期值+上期值」和指标类型，"
    "计算每个对象的贡献度并排序，返回贡献度排行与自校验结果，用于定位指标变化的主因。"
    "使用时机：归因分析时，先用 run_sql 查出两期数据，再调本工具算贡献度。"
    "参数说明：type 为指标类型，additive=加法型（可加指标按维度拆，如收入按部门），"
    "multiplicative=乘法型（链路指标按因子拆，如收入=交易笔数×单笔均价），"
    "ratio=除法型（比值指标按维度拆，如客单价=收入÷客户数）；"
    'additive/multiplicative 的 data_json 每项 {"label":名称,"cur":本期值,"prev":上期值}，'
    'ratio 的 data_json 每项 {"label":名称,"curNum":分子本期,"prevNum":分子上期,'
    '"curDen":分母本期,"prevDen":分母上期}。'
    "本工具只算贡献度，不查数据、不知道分解关系；请用 run_sql 查好两期数据后传入。"
    "输出中的自校验只核对所传这批数据的加总关系，不判断数据是否查全：只传 TopN 时以"
    "批内合计为基数，校验照样通过，但结论只反映批内。"
)


@dataclass(frozen=True)
class _DataPoint:
    label: str
    cur: float
    prev: float


@dataclass(frozen=True)
class _RatioPoint:
    label: str
    cur_num: float
    prev_num: float
    cur_den: float
    prev_den: float


@dataclass(frozen=True)
class _Contribution:
    label: str
    delta: float
    amount: float
    ratio: float


# ---------------------------------------------------------------- entry point
def compute_contribution(kind: str, data_json: str) -> str:
    """Validate inputs and dispatch to the additive / multiplicative / ratio path."""
    if not kind or not kind.strip() or not data_json or not data_json.strip():
        return (
            "❌ 参数不能为空。type 取 additive / multiplicative / ratio，"
            "data_json 为 JSON 数组。"
        )

    t = kind.strip().lower()

    # Ratio data points carry numerator/denominator, so parse them separately.
    if t == "ratio":
        try:
            ratio_points = _parse_ratio_points(data_json)
        except Exception as exc:  # noqa: BLE001 - return an actionable message
            return (
                f"❌ data_json 解析失败：{exc}\n"
                '正确格式（ratio）：[{"label":"华东","curNum":5.0,"prevNum":6.0,'
                '"curDen":100,"prevDen":110}]'
            )
        if not ratio_points:
            return (
                "❌ data_json 为空数组，请提供至少一个 "
                "{label, curNum, prevNum, curDen, prevDen} 对象。"
            )
        if len(ratio_points) > MAX_POINTS:
            return f"❌ 对象数量超过上限 {MAX_POINTS}。请先按维度聚合，或只传 Top-N 对象。"
        try:
            return _ratio(ratio_points)
        except Exception as exc:  # noqa: BLE001
            return f"❌ 计算失败：{exc}"

    try:
        points = _parse_points(data_json)
    except Exception as exc:  # noqa: BLE001 - return an actionable message
        return (
            f"❌ data_json 解析失败：{exc}\n"
            '正确格式：[{"label":"华东","cur":5.0,"prev":6.6},'
            '{"label":"华南","cur":3.2,"prev":3.5}]'
        )
    if not points:
        return "❌ data_json 为空数组，请提供至少一个 {label, cur, prev} 对象。"
    if len(points) > MAX_POINTS:
        return (
            f"❌ 对象数量超过上限 {MAX_POINTS}。请先按维度聚合，或只传 Top-N 对象"
            "（注意：传 Top-N 截断数据时，工具会把这批对象的合计当作基数，"
            "算出的贡献度只反映批内相对关系，自校验依旧闭合，不能据此判断数据是否完整）。"
        )

    try:
        if t == "additive":
            return _additive(points)
        if t == "multiplicative":
            return _multiplicative(points)
        return (
            f"❌ 不支持的 type：{kind}。仅支持 additive（加法型）、"
            "multiplicative（乘法型）或 ratio（除法型）。"
        )
    except Exception as exc:  # noqa: BLE001
        return f"❌ 计算失败：{exc}"


# ── additive: contribution = (cur - prev) / previous total ──
def _additive(points: list[_DataPoint]) -> str:
    prev_total = sum(p.prev for p in points)
    total_delta = sum(p.cur - p.prev for p in points)
    delta_pct = 0.0 if prev_total == 0 else total_delta / prev_total * 100
    # When the total change is ~0, the ratio (delta / totalDelta) blows up
    # (±10000%); treat it as meaningless and zero it out.
    tiny_delta = abs(total_delta) < 1e-9 * max(1.0, abs(prev_total))

    items: list[_Contribution] = []
    for p in points:
        delta = p.cur - p.prev
        amount = 0.0 if prev_total == 0 else delta / prev_total
        ratio = 0.0 if tiny_delta else delta / total_delta
        items.append(_Contribution(p.label, delta, amount, ratio))
    items = _rank(items)

    lines = [
        "## 贡献度计算（加法型）",
        "",
        f"- 上期总值：{_fmt(prev_total)}，总变化：{_fmt(total_delta)}（{_fmt_pct(delta_pct)}）",
        "",
    ]
    if tiny_delta:
        lines += ["⚠ 总变化接近 0，各对象的占比无意义，已置 0。请直接看变化量列。", ""]
    lines += [
        "| 排名 | 对象 | 变化量 | 贡献度(变化/上期总值) | 占比 |",
        "|---|---|---|---|---|",
    ]
    for i, c in enumerate(items, start=1):
        lines.append(
            f"| {i} | {c.label} | {_fmt(c.delta)} | {_fmt_pct(c.amount * 100)} "
            f"| {_fmt_pct(c.ratio * 100)} |"
        )
    lines.append("")
    # Self-check: additive Σdelta = totalDelta is an identity; verify the
    # contribution sum ≈ period-over-period change rate.
    amount_sum = sum(c.amount for c in items)
    lines.append(
        f"自校验：贡献度之和 = {_fmt_pct(amount_sum * 100)}，"
        f"环比变化率 = {_fmt_pct(delta_pct)}（两者应一致，恒等成立）"
    )
    return "\n".join(lines).strip()


# ── multiplicative: LMDI log-mean decomposition ──
def _multiplicative(points: list[_DataPoint]) -> str:
    for p in points:
        if p.cur <= 0 or p.prev <= 0:
            return (
                "❌ 乘法型要求所有因子的本期值/上期值都 > 0（需取对数）。"
                f"出现非正值：{p.label} cur={p.cur} prev={p.prev}。请检查数据，或改用加法型。"
            )

    v_t = math.prod(p.cur for p in points)
    v_0 = math.prod(p.prev for p in points)
    total_delta = v_t - v_0

    if abs(total_delta) < 1e-12:
        return (
            f"⚠ 总变化为 0（本期乘积 = 上期乘积 = {_fmt(v_t)}）。注意：各因子可能变化相互抵消"
            "（如笔数 +10% 而均价 −9.1%），此时 LMDI 权重不稳定，无法给出可靠的因子贡献额；"
            "若需分析相互抵消情形，请分别报告各因子的变化率。"
        )

    # Log-mean weight L(a, b) = (a - b) / (ln a - ln b).
    log_weight = total_delta / (math.log(v_t) - math.log(v_0))

    items: list[_Contribution] = []
    for p in points:
        amount = log_weight * math.log(p.cur / p.prev)  # LMDI factor contribution
        ratio = 0.0 if total_delta == 0 else amount / total_delta
        factor_pct = (p.cur / p.prev - 1) * 100  # factor change rate (%)
        items.append(_Contribution(p.label, factor_pct, amount, ratio))
    items = _rank(items)

    lines = [
        "## 贡献度计算（乘法型，LMDI 对数分解）",
        "",
        f"- 指标本期值 = {_fmt(v_t)}，上期值 = {_fmt(v_0)}，总变化 = {_fmt(total_delta)}",
        "",
        "| 排名 | 因子 | 因子变化率 | 贡献额(LMDI) | 占比 |",
        "|---|---|---|---|---|",
    ]
    for i, c in enumerate(items, start=1):
        lines.append(
            f"| {i} | {c.label} | {_fmt_pct(c.delta)} | {_fmt(c.amount)} "
            f"| {_fmt_pct(c.ratio * 100)} |"
        )
    lines.append("")
    # Self-check: LMDI decomposes perfectly, so Σcontributions = total change.
    amount_sum = sum(c.amount for c in items)
    ok = abs(amount_sum - total_delta) <= abs(total_delta) * CHECK_TOLERANCE
    lines.append(
        f"自校验：贡献额之和 = {_fmt(amount_sum)}，总变化 = {_fmt(total_delta)}"
        + ("（✅ 一致，LMDI 完美分解）" if ok else "（❌ 偏差超出容差，结果不可信，请重新传数据）")
    )
    return "\n".join(lines).strip()


# ── ratio: symmetric shift-share structure decomposition ──
def _ratio(points: list[_RatioPoint]) -> str:
    cur_den_total = sum(p.cur_den for p in points)
    prev_den_total = sum(p.prev_den for p in points)
    if cur_den_total <= 0 or prev_den_total <= 0:
        return (
            f"❌ 除法型要求分母合计 > 0，当前本期分母合计 = {_fmt(cur_den_total)}，"
            f"上期分母合计 = {_fmt(prev_den_total)}。请检查数据。"
        )

    cur_rate = sum(p.cur_num for p in points) / cur_den_total
    prev_rate = sum(p.prev_num for p in points) / prev_den_total
    total_delta = cur_rate - prev_rate

    # A single dimension's denominator must be > 0, else its rate/weight is NaN
    # and poisons the whole decomposition.
    for p in points:
        if p.cur_den <= 0 or p.prev_den <= 0:
            return (
                f"❌ 除法型要求每个维度的分母（本期/上期）都 > 0。维度「{p.label}」分母为 0"
                f"（curDen={_fmt(p.cur_den)}，prevDen={_fmt(p.prev_den)}），"
                "其比率与权重无法计算。建议剔除该维度，或合并进「其他」桶后重算。"
            )

    if abs(total_delta) < 1e-12:
        return f"⚠ 总变化为 0（本期比率 = 上期比率 = {_fmt(cur_rate)}），无需归因。"

    rate_list: list[_Contribution] = []
    struct_list: list[_Contribution] = []
    for p in points:
        r = p.cur_num / p.cur_den
        r0 = p.prev_num / p.prev_den
        w = p.cur_den / cur_den_total
        w0 = p.prev_den / prev_den_total

        rate_contrib = (r - r0) * (w0 + w) / 2  # fluctuation contribution
        struct_contrib = (w - w0) * (r0 + r) / 2  # structure contribution

        rate_list.append(_Contribution(p.label, r - r0, rate_contrib, rate_contrib / total_delta))
        struct_list.append(
            _Contribution(p.label, w - w0, struct_contrib, struct_contrib / total_delta)
        )
    rate_list = _rank(rate_list)
    struct_list = _rank(struct_list)

    rate_sum = sum(c.amount for c in rate_list)
    struct_sum = sum(c.amount for c in struct_list)
    ok = abs(rate_sum + struct_sum - total_delta) <= abs(total_delta) * CHECK_TOLERANCE

    lines = [
        "## 贡献度计算（除法型，结构分解）",
        "",
        f"- 指标（比率）本期值 = {_fmt(cur_rate)}，上期值 = {_fmt(prev_rate)}，"
        f"总变化 = {_fmt(total_delta)}",
        "",
        "### 波动贡献（各维度自身比率变化）",
        "",
        "| 排名 | 维度 | 比率变化 | 波动贡献 | 占比 |",
        "|---|---|---|---|---|",
    ]
    for i, c in enumerate(rate_list, start=1):
        lines.append(
            f"| {i} | {c.label} | {_fmt(c.delta)} | {_fmt(c.amount)} "
            f"| {_fmt_pct(c.ratio * 100)} |"
        )

    lines += [
        "",
        "### 结构贡献（各维度占比变化）",
        "",
        "| 排名 | 维度 | 占比变化 | 结构贡献 | 占比 |",
        "|---|---|---|---|---|",
    ]
    for i, c in enumerate(struct_list, start=1):
        lines.append(
            f"| {i} | {c.label} | {_fmt(c.delta)} | {_fmt(c.amount)} "
            f"| {_fmt_pct(c.ratio * 100)} |"
        )

    lines += [
        "",
        "### 汇总",
        "",
        f"- 波动贡献合计：{_fmt(rate_sum)}（占 {_fmt_pct(rate_sum / total_delta * 100)}）",
        f"- 结构贡献合计：{_fmt(struct_sum)}（占 {_fmt_pct(struct_sum / total_delta * 100)}）",
    ]
    lines.append(
        f"自校验：波动 + 结构 = {_fmt(rate_sum + struct_sum)}，总变化 = {_fmt(total_delta)}"
        + ("（✅ 一致，对称分解恒等）" if ok else "（❌ 偏差超出容差，结果不可信，请重新传数据）")
    )
    return "\n".join(lines).strip()


# ------------------------------------------------------------- parse / helpers
def _parse_points(data_json: str) -> list[_DataPoint]:
    raw = json.loads(data_json)
    if not isinstance(raw, list):
        raise ValueError("data_json 必须是 JSON 数组")
    points: list[_DataPoint] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"数组元素必须是对象：{item}")
        label = str(item.get("label", ""))
        cur = _to_float(item.get("cur"))
        prev = _to_float(item.get("prev"))
        if cur is None or prev is None:
            raise ValueError(f"对象 {label} 的 cur/prev 不是数字：{item}")
        points.append(_DataPoint(label, cur, prev))
    return points


def _parse_ratio_points(data_json: str) -> list[_RatioPoint]:
    raw = json.loads(data_json)
    if not isinstance(raw, list):
        raise ValueError("data_json 必须是 JSON 数组")
    points: list[_RatioPoint] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"数组元素必须是对象：{item}")
        label = str(item.get("label", ""))
        cur_num = _to_float(item.get("curNum"))
        prev_num = _to_float(item.get("prevNum"))
        cur_den = _to_float(item.get("curDen"))
        prev_den = _to_float(item.get("prevDen"))
        if cur_num is None or prev_num is None or cur_den is None or prev_den is None:
            raise ValueError(
                f"对象 {label} 的 curNum/prevNum/curDen/prevDen 不是数字：{item}"
            )
        points.append(_RatioPoint(label, cur_num, prev_num, cur_den, prev_den))
    return points


def _to_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        out = float(value)
    elif isinstance(value, str):
        try:
            out = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def _rank(items: list[_Contribution]) -> list[_Contribution]:
    """Sort by absolute contribution descending, then label (stable tie-break)."""
    return sorted(items, key=lambda c: (-abs(c.amount), c.label))


def _fmt(value: float) -> str:
    """Round to 4 decimals HALF_UP and strip trailing zeros (Java ``fmt``)."""
    try:
        rounded = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return str(value)
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _fmt_pct(value: float) -> str:
    return f"{value:.2f}%"


def build_contribution_tool() -> BaseTool:
    """Build the ``contribution`` tool (registered lazily in ``deps``)."""

    @tool("contribution", description=_DESCRIPTION)
    def contribution(type: str, data_json: str) -> str:
        """Compute contribution/attribution for a metric's period-over-period change."""
        return compute_contribution(type, data_json)

    return contribution


__all__ = ["MAX_POINTS", "build_contribution_tool", "compute_contribution"]
