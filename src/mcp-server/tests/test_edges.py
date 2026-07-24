"""edges 工具测试。"""

from __future__ import annotations


def _two(tools):
    a = tools["node_create"](type="company_listed", name="A公司")
    b = tools["node_create"](type="company_private", name="B公司")
    return a["node_id"], b["node_id"]


def test_edge_create_with_params_and_validity(tools, fresh_case_with_session):
    a, b = _two(tools)
    result = tools["edge_create"](
        source_id=a, target_id=b, type="equity_control",
        params={"stake_pct": 0.54, "shares_held": 678000000},
        valid_from="2020-01-01", valid_to=None,
    )
    assert result["created"] is True
    fetched = tools["edge_get"](edge_id=result["edge_id"])
    assert fetched["params"]["stake_pct"] == 0.54
    assert fetched["valid_from"] == "2020-01-01"
    assert "intensity" not in fetched  # intensity 已删除


def test_edge_create_rejects_invalid_type(tools, fresh_case_with_session):
    a, b = _two(tools)
    result = tools["edge_create"](source_id=a, target_id=b, type="bogus_relation")
    assert result["error"] == "invalid_type"


def test_edge_dedup(tools, fresh_case_with_session):
    a, b = _two(tools)
    first = tools["edge_create"](source_id=a, target_id=b, type="supply")
    second = tools["edge_create"](source_id=a, target_id=b, type="supply")
    assert first["created"] is True
    assert second["created"] is False
    assert second["deduplicated"] is True
    assert first["edge_id"] == second["edge_id"]


def test_edge_invalid_reference(tools, fresh_case_with_session):
    a, _ = _two(tools)
    result = tools["edge_create"](
        source_id=a, target_id="nonexistent", type="supply"
    )
    assert result["error"] == "invalid_reference"


def test_edge_update_params_and_validity(tools, fresh_case_with_session):
    a, b = _two(tools)
    e = tools["edge_create"](
        source_id=a, target_id=b, type="guarantee",
        params={"amount": 1e8, "currency": "CNY"},
    )
    updated = tools["edge_update"](
        edge_id=e["edge_id"],
        params={"amount": 2e8, "currency": "CNY"},
        valid_from="2024-01-01",
        verification_status="verified",
    )
    assert updated["params"]["amount"] == 2e8
    assert updated["valid_from"] == "2024-01-01"
    assert updated["verification_status"] == "verified"


def test_edges_from_node_as_of_filter(tools, fresh_case_with_session):
    a, b = _two(tools)
    tools["edge_create"](
        source_id=a, target_id=b, type="employment",
        valid_from="2020-01-01", valid_to="2022-12-31",
    )
    # 改 type 才能避免 dedup（同 source+target+type+direction 会合并）
    tools["edge_create"](
        source_id=a, target_id=b, type="supply",
        valid_from="2023-01-01", valid_to=None,
    )
    in_2021 = tools["edges_from_node"](node_id=a, as_of="2021-06-01")
    in_2024 = tools["edges_from_node"](node_id=a, as_of="2024-06-01")
    in_2021_types = {e["type"] for e in in_2021}
    in_2024_types = {e["type"] for e in in_2024}
    assert in_2021_types == {"employment"}
    assert in_2024_types == {"supply"}


def test_edge_undirected_normalizes_endpoint_order(tools, fresh_case_with_session):
    a, b = _two(tools)
    # 反向传，type=related_party_transaction（无向约定在 our schema 里是 directed，需用 undirected direction）
    e1 = tools["edge_create"](
        source_id=a, target_id=b, type="business_relation", direction="undirected"
    )
    e2 = tools["edge_create"](
        source_id=b, target_id=a, type="business_relation", direction="undirected"
    )
    assert e1["edge_id"] == e2["edge_id"]  # 端点规范化后命中 dedup
