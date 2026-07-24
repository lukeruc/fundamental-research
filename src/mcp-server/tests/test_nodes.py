"""nodes 工具测试。"""

from __future__ import annotations


def test_node_create_with_full_fields(tools, fresh_case_with_session):
    result = tools["node_create"](
        type="company_listed",
        name="贵州茅台",
        usci="91520000MA6G8X9X0X",
        aliases=["茅台股份", "600519.SH"],
        metadata={"sw_l1": "食品饮料", "listing_date": "2001-08-27"},
        confidence="high",
    )
    assert result["node_id"]
    assert result["usci"] == "91520000MA6G8X9X0X"
    assert result["aliases"] == ["茅台股份", "600519.SH"]
    assert result["metadata"]["sw_l1"] == "食品饮料"


def test_node_create_rejects_invalid_type(tools, fresh_case_with_session):
    result = tools["node_create"](type="bogus_type", name="x")
    assert result["error"] == "invalid_type"


def test_node_search_by_usci(tools, fresh_case_with_session):
    tools["node_create"](type="company_listed", name="A", usci="USCI001")
    tools["node_create"](type="company_listed", name="B", usci="USCI002")
    hits = tools["node_search"](usci="USCI001")
    assert len(hits) == 1
    assert hits[0]["name"] == "A"
    assert hits[0]["usci"] == "USCI001"


def test_node_search_by_name_pattern(tools, fresh_case_with_session):
    tools["node_create"](type="company_listed", name="贵州茅台")
    tools["node_create"](type="company_listed", name="茅台股份")
    tools["node_create"](type="company_listed", name="五粮液")
    hits = tools["node_search"](name_pattern="茅台")
    assert len(hits) == 2


def test_node_update_aliases_and_metadata(tools, fresh_case_with_session):
    n = tools["node_create"](type="person", name="张三")
    updated = tools["node_update"](
        node_id=n["node_id"],
        aliases=["Zhang San"],
        metadata={"birth_year": 1972},
        exploration_status="exploring",
    )
    assert updated["aliases"] == ["Zhang San"]
    assert updated["metadata"]["birth_year"] == 1972
    assert updated["exploration_status"] == "exploring"


def test_node_get_includes_edges_and_sources(tools, fresh_case_with_session):
    n = tools["node_create"](
        type="company_listed", name="X",
        source_chain_entry={"source_name": "巨潮资讯", "source_reliability": "B"},
    )
    fetched = tools["node_get"](node_id=n["node_id"])
    assert fetched["name"] == "X"
    assert len(fetched["source_chains"]) == 1
    assert fetched["source_chains"][0]["source_name"] == "巨潮资讯"
    assert fetched["edges"] == []


def test_node_update_not_found(tools, fresh_case_with_session):
    result = tools["node_update"](node_id="nonexistent", body="x")
    assert result["error"] == "not_found"


def test_node_list_gaps_filters_by_status(tools, fresh_case_with_session):
    a = tools["node_create"](type="person", name="A")
    tools["node_create"](type="person", name="B")
    tools["node_update"](node_id=a["node_id"], exploration_status="explored")
    gaps = tools["node_list_gaps"]()
    # B 仍是 unexplored，应被列出；A 已 explored 不列
    names = [g["name"] for g in gaps]
    assert "B" in names
    assert "A" not in names
