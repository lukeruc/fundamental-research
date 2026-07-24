"""events 工具测试。"""

from __future__ import annotations


def _company(tools):
    return tools["node_create"](type="company_listed", name="A公司")["node_id"]


def test_event_create_with_related_ids(tools, fresh_case_with_session):
    primary = _company(tools)
    other = tools["node_create"](type="company_private", name="关联方")["node_id"]
    result = tools["event_create"](
        at="2024-05-01", type="regulatory_query",
        primary_entity_id=primary, related_ids=[other],
        summary="收到上交所问询函",
        params={"regulator": "SSE", "query_no": "上证公函【2024】0123号"},
        disclosed_at="2024-05-03",
    )
    assert result["event_id"]
    fetched = tools["event_get"](event_id=result["event_id"])
    assert fetched["related_ids"] == [other]
    assert fetched["params"]["regulator"] == "SSE"


def test_event_create_rejects_invalid_type(tools, fresh_case_with_session):
    result = tools["event_create"](at="2024-01-01", type="bogus_event")
    assert result["error"] == "invalid_type"


def test_event_list_filters_by_entity_via_primary(tools, fresh_case_with_session):
    a = _company(tools)
    b = tools["node_create"](type="company_listed", name="B公司")["node_id"]
    tools["event_create"](at="2024-01-01", type="announcement", primary_entity_id=a)
    tools["event_create"](at="2024-02-01", type="announcement", primary_entity_id=b)
    hits_a = tools["event_list"](entity_id=a)
    hits_b = tools["event_list"](entity_id=b)
    assert len(hits_a) == 1
    assert len(hits_b) == 1


def test_event_list_filters_by_entity_via_related_ids(tools, fresh_case_with_session):
    a = _company(tools)
    b = tools["node_create"](type="company_listed", name="B")["node_id"]
    # 把 b 作为 related_ids，primary 是 a
    tools["event_create"](
        at="2024-01-01", type="m_and_a", primary_entity_id=a, related_ids=[b]
    )
    # 通过 b 查也应能命中
    hits_via_related = tools["event_list"](entity_id=b)
    assert len(hits_via_related) == 1


def test_event_timeline_orders_ascending(tools, fresh_case_with_session):
    eid = _company(tools)
    tools["event_create"](at="2024-03-01", type="announcement", primary_entity_id=eid)
    tools["event_create"](at="2024-01-01", type="announcement", primary_entity_id=eid)
    tools["event_create"](at="2024-02-01", type="announcement", primary_entity_id=eid)
    tl = tools["event_timeline"](entity_id=eid)
    assert [e["at"] for e in tl] == ["2024-01-01", "2024-02-01", "2024-03-01"]
