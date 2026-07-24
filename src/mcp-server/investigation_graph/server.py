"""基本面研究图谱 MCP Server — FastMCP 入口。

fork 自 intelligence-graph 并按 data-model.md §二扩展：
- nodes 加 usci/aliases/metadata/canonical_id
- edges 删 intensity，加 params/valid_from/valid_to
- 新增 facts/events/gaps/uncertainty/bfs_queue 五张表与对应工具
"""

from __future__ import annotations

from mcp.server import FastMCP

from investigation_graph.tools.bfs import register_bfs_tools
from investigation_graph.tools.edges import register_edge_tools
from investigation_graph.tools.events import register_event_tools
from investigation_graph.tools.facts import register_fact_tools
from investigation_graph.tools.gaps import register_gap_tools
from investigation_graph.tools.graph import register_graph_tools
from investigation_graph.tools.identity import register_identity_tools
from investigation_graph.tools.nodes import register_node_tools
from investigation_graph.tools.reports import register_report_tools
from investigation_graph.tools.sessions import register_session_tools
from investigation_graph.tools.uncertainty import register_uncertainty_tools


mcp = FastMCP(
    "investigation-graph-fundamental",
    instructions=(
        "基本面研究图谱存储引擎。每个案件一个 SQLite 文件（case.db），"
        "MCP Server 维护一个活跃数据库路径。"
        "包含 sessions / nodes / edges / facts / events / gaps / uncertainty / bfs 八类工具。"
    ),
)

register_session_tools(mcp)
register_node_tools(mcp)
register_edge_tools(mcp)
register_graph_tools(mcp)
register_identity_tools(mcp)
register_report_tools(mcp)
register_fact_tools(mcp)
register_event_tools(mcp)
register_gap_tools(mcp)
register_uncertainty_tools(mcp)
register_bfs_tools(mcp)


def main() -> None:
    mcp.run()
