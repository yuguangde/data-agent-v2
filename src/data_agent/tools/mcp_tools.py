"""Chart tools backed by the AntV MCP server (``@antv/mcp-server-chart``).

The server exposes ~27 ``generate_*_chart`` tools over stdio. They are
discovered once at startup and registered as **lazy** tools (family:
``visualization``): never resident, only bound after ``load_tools`` names them,
so a chart capability is loaded on demand when the model actually needs a chart.

Discovery is async but the tools it returns hold a reentrant FastMCP client, so
they stay callable for the app's lifetime (each call reconnects). Any failure —
disabled, npx missing, network down — degrades to "no chart tools" so the rest
of the agent keeps working.
"""

from __future__ import annotations

import asyncio
import logging
import shlex

from langchain_core.tools import BaseTool

from ..config import Settings

logger = logging.getLogger(__name__)

# Per-chart-type Chinese/English search synonyms. The MCP tool descriptions are
# English; without these a Chinese query like 「饼图」 cannot tell generate_pie_chart
# from generate_line_chart (the lexical catalog only sees English text). Attached
# to each tool's metadata as ``search_keywords`` and indexed by ToolCatalog.
_CHART_KEYWORDS: dict[str, str] = {
    "generate_area_chart": "面积图 堆叠面积图 区域图 area",
    "generate_bar_chart": "柱状图 条形图 直方图 bar histogram",
    "generate_boxplot_chart": "箱线图 箱型图 boxplot box",
    "generate_column_chart": "柱状图 竖柱状图 条形图 column bar",
    "generate_district_map": "区域地图 行政区地图 省市地图 map district",
    "generate_dual_axes_chart": "双轴图 双坐标轴图 dual axes",
    "generate_fishbone_diagram": "鱼骨图 因果图 fishbone",
    "generate_flow_diagram": "流程图 flow diagram",
    "generate_funnel_chart": "漏斗图 funnel",
    "generate_histogram_chart": "直方图 分布图 histogram bar",
    "generate_line_chart": "折线图 趋势图 走势图 时间序列图 line trend",
    "generate_liquid_chart": "水波图 水位图 液体图 liquid",
    "generate_mind_map": "思维导图 脑图 mindmap mind",
    "generate_network_graph": "关系图 网络图 network graph",
    "generate_organization_chart": "组织架构图 组织结构图 organization",
    "generate_path_map": "路径地图 路线图 path map",
    "generate_pie_chart": "饼图 环形图 圆环图 扇形图 pie donut",
    "generate_pin_map": "标记地图 定位地图 打点地图 pin map",
    "generate_radar_chart": "雷达图 蛛网图 radar",
    "generate_sankey_chart": "桑基图 流向图 sankey",
    "generate_scatter_chart": "散点图 scatter",
    "generate_spreadsheet": "表格 电子表格 table spreadsheet",
    "generate_treemap_chart": "矩形树图 树状图 treemap",
    "generate_venn_chart": "韦恩图 维恩图 交集图 venn",
    "generate_violin_chart": "小提琴图 violin",
    "generate_waterfall_chart": "瀑布图 waterfall",
    "generate_word_cloud_chart": "词云图 词云 wordcloud",
}
_GENERIC_CHART_KEYWORDS = "图表 可视化 图形 绘图 plot chart graph visualization"


def _server_env(settings: Settings) -> dict[str, str] | None:
    """Map settings into the chart server's environment variables."""
    env: dict[str, str] = {}
    if settings.chart_mcp_vis_request_server:
        env["VIS_REQUEST_SERVER"] = settings.chart_mcp_vis_request_server
    if settings.chart_mcp_service_id:
        env["SERVICE_ID"] = settings.chart_mcp_service_id
    disabled = ",".join(
        s.strip() for s in settings.chart_mcp_disabled_tools.split(",") if s.strip()
    )
    if disabled:
        env["DISABLED_TOOLS"] = disabled
    return env or None


def _disabled_names(settings: Settings) -> set[str]:
    return {s.strip() for s in settings.chart_mcp_disabled_tools.split(",") if s.strip()}


async def discover_chart_tools(settings: Settings) -> list[BaseTool]:
    """Discover the chart server's tools as lazy LangChain tools.

    Returns an empty list (never raises) when disabled or when the server cannot
    be reached, so startup is not blocked by an optional capability.
    """
    if not settings.chart_mcp_enabled:
        return []

    try:
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport
        from langchain.mcp import as_langchain_tool
    except ImportError as exc:  # pragma: no cover - dependency guard
        logger.warning("chart MCP unavailable (missing dependency): %s", exc)
        return []

    args = shlex.split(settings.chart_mcp_args)
    transport = StdioTransport(
        command=settings.chart_mcp_command,
        args=args,
        env=_server_env(settings),
    )
    client = Client(transport, timeout=settings.chart_mcp_timeout_seconds)
    hidden = _disabled_names(settings)

    async def _discover() -> list[BaseTool]:
        async with client:
            remote = await client.list_tools()
            allowed = [t for t in remote if t.name not in hidden]
            tools: list[BaseTool] = []
            for remote_tool in allowed:
                lc_tool = await as_langchain_tool(remote_tool, client)
                keywords = _CHART_KEYWORDS.get(lc_tool.name, _GENERIC_CHART_KEYWORDS)
                lc_tool.metadata = {**(lc_tool.metadata or {}), "search_keywords": keywords}
                tools.append(lc_tool)
            return tools

    try:
        tools = await asyncio.wait_for(_discover(), timeout=settings.chart_mcp_timeout_seconds + 10)
    except Exception as exc:  # noqa: BLE001 - optional capability, never fatal
        logger.warning("chart MCP discovery failed: %s", exc)
        return []

    logger.info(
        "chart MCP ready: %d tools (%s)",
        len(tools),
        ", ".join(t.name for t in tools[:5]) + ("…" if len(tools) > 5 else ""),
    )
    return tools


__all__ = ["discover_chart_tools"]
