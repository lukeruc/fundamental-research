"""facts 工具测试。"""

from __future__ import annotations


def _company(tools):
    return tools["node_create"](type="company_listed", name="A公司")["node_id"]


def test_fact_upsert_and_get(tools, fresh_case_with_session):
    eid = _company(tools)
    upserted = tools["fact_upsert"](
        entity_id=eid, metric="revenue", period="2023",
        value=1.5e11, unit="CNY", scale="yuan",
        as_reported_at="2024-03-28",
    )
    assert upserted["created"] is True
    fetched = tools["fact_get"](entity_id=eid, metric="revenue", period="2023")
    assert fetched["value"] == 1.5e11
    assert fetched["as_reported_at"] == "2024-03-28"


def test_fact_upsert_rejects_derived_metric(tools, fresh_case_with_session):
    eid = _company(tools)
    result = tools["fact_upsert"](
        entity_id=eid, metric="gross_margin", period="2023", value=0.5
    )
    assert result["error"] == "invalid_metric"


def test_fact_upsert_rejects_unknown_entity(tools, fresh_case_with_session):
    result = tools["fact_upsert"](
        entity_id="nonexistent", metric="revenue", period="2023", value=100
    )
    assert result["error"] == "invalid_reference"


def test_fact_upsert_is_idempotent(tools, fresh_case_with_session):
    eid = _company(tools)
    tools["fact_upsert"](entity_id=eid, metric="revenue", period="2023", value=100)
    second = tools["fact_upsert"](entity_id=eid, metric="revenue", period="2023", value=200)
    assert second["created"] is False
    fetched = tools["fact_get"](entity_id=eid, metric="revenue", period="2023")
    assert fetched["value"] == 200


def test_fact_series_returns_time_order(tools, fresh_case_with_session):
    eid = _company(tools)
    for period, value in [("2021", 100), ("2023", 300), ("2022", 200)]:
        tools["fact_upsert"](entity_id=eid, metric="revenue", period=period, value=value)
    series = tools["fact_series"](entity_id=eid, metric="revenue")
    assert [f["period"] for f in series] == ["2021", "2022", "2023"]


def test_fact_upsert_with_source_chain(tools, fresh_case_with_session):
    eid = _company(tools)
    tools["fact_upsert"](
        entity_id=eid, metric="revenue", period="2023", value=1e10,
        source_chain_entry={"source_name": "2023 年年度报告"},
    )
    fetched = tools["fact_get"](entity_id=eid, metric="revenue", period="2023")
    # source_chain 写入应可见
    from investigation_graph.db import db_connection
    with db_connection() as db:
        rows = db.execute(
            "SELECT source_name FROM source_chains WHERE target_type='fact' AND target_id=?",
            (fetched["id"],),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["source_name"] == "2023 年年度报告"


def test_fact_with_auditor_text_metric(tools, fresh_case_with_session):
    """审计意见用文本型 metric：value 不存数字，原文进 params。"""
    eid = _company(tools)
    tools["fact_upsert"](
        entity_id=eid, metric="auditor_opinion_type", period="2023",
        params={"text": "unqualified"},
    )
    fetched = tools["fact_get"](entity_id=eid, metric="auditor_opinion_type", period="2023")
    assert fetched["params"]["text"] == "unqualified"
    assert fetched["value"] is None
