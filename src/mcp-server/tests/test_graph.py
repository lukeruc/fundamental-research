"""graph 工具测试。"""

from __future__ import annotations


def _build_chain(tools):
    a = tools["node_create"](type="company_listed", name="母公司")
    b = tools["node_create"](type="company_private", name="子公司1")
    c = tools["node_create"](type="company_private", name="孙公司")
    tools["edge_create"](source_id=a["node_id"], target_id=b["node_id"], type="equity_control")
    tools["edge_create"](source_id=b["node_id"], target_id=c["node_id"], type="equity_control")
    return a, b, c


def test_graph_snapshot_counts(tools, fresh_case_with_session):
    _build_chain(tools)
    snap = tools["graph_snapshot"]()
    assert snap["summary"]["total_nodes"] == 3
    assert snap["summary"]["total_edges"] == 2


def test_graph_path_two_hops(tools, fresh_case_with_session):
    a, _, c = _build_chain(tools)
    result = tools["graph_path"](
        source_node_id=a["node_id"], target_node_id=c["node_id"], max_depth=3
    )
    assert result["path"] is not None
    assert len(result["path"]) == 3  # a -> b -> c


def test_graph_path_not_found(tools, fresh_case_with_session):
    a, _, c = _build_chain(tools)
    result = tools["graph_path"](
        source_node_id=a["node_id"], target_node_id=c["node_id"], max_depth=1
    )
    assert result["path"] is None


def test_graph_neighbors_depth_two(tools, fresh_case_with_session):
    a, _, _ = _build_chain(tools)
    result = tools["graph_neighbors"](node_id=a["node_id"], depth=2)
    assert len(result["nodes"]) == 2  # b 和 c
