"""identity 工具测试。"""

from __future__ import annotations


def test_identity_edge_create_carries_match_basis(tools, fresh_case_with_session):
    a = tools["node_create"](type="company_private", name="X有限公司")
    b = tools["node_create"](type="company_private", name="X有限公司")
    result = tools["identity_edge_create"](
        node_a_id=a["node_id"], node_b_id=b["node_id"], match_basis="multi_field_match"
    )
    assert result["created"] is True
    edge = tools["edge_get"](edge_id=result["edge_id"])
    assert edge["type"] == "identity"
    assert edge["direction"] == "undirected"
    assert edge["params"]["match_basis"] == "multi_field_match"


def test_identity_edge_dedup(tools, fresh_case_with_session):
    a = tools["node_create"](type="company_private", name="A")
    b = tools["node_create"](type="company_private", name="A")
    e1 = tools["identity_edge_create"](node_a_id=a["node_id"], node_b_id=b["node_id"])
    e2 = tools["identity_edge_create"](node_a_id=a["node_id"], node_b_id=b["node_id"])
    assert e1["created"] is True
    assert e2["created"] is False
    assert e1["edge_id"] == e2["edge_id"]


def test_node_merge_sets_canonical_id(tools, fresh_case_with_session):
    a = tools["node_create"](type="company_private", name="A公司", usci="U1")
    b = tools["node_create"](type="company_private", name="A公司", usci="U1")
    result = tools["node_merge"](node_ids=[a["node_id"], b["node_id"]], reason="usci_match")
    assert result["merged_node_id"] == a["node_id"]
    assert result["absorbed_node_ids"] == [b["node_id"]]
    # b 现在的 canonical_id 指向 a
    fetched_b = tools["node_get"](node_id=b["node_id"])
    assert fetched_b["canonical_id"] == a["node_id"]


def test_node_unmerge_clears_canonical_id(tools, fresh_case_with_session):
    a = tools["node_create"](type="company_private", name="A")
    b = tools["node_create"](type="company_private", name="A")
    tools["node_merge"](node_ids=[a["node_id"], b["node_id"]])
    result = tools["node_unmerge"](node_id=a["node_id"])
    assert result["restored_node_ids"] == [b["node_id"]]
    fetched_b = tools["node_get"](node_id=b["node_id"])
    assert fetched_b["canonical_id"] is None
