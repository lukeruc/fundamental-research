"""uncertainty 工具测试。"""

from __future__ import annotations


def _fact(tools, fresh_case_with_session):
    eid = tools["node_create"](type="company_listed", name="A")["node_id"]
    f = tools["fact_upsert"](entity_id=eid, metric="revenue", period="2023", value=1e10)
    return f["fact_id"]


def test_uncertainty_create_and_list(tools, fresh_case_with_session):
    fid = _fact(tools, fresh_case_with_session)
    result = tools["uncertainty_create"](
        kind="conflicting", target_type="fact", target_id=fid,
        detail="年报营收与数据库不一致", severity=0.8,
    )
    assert result["uncertainty_id"]
    listed = tools["uncertainty_list"](target_type="fact", target_id=fid)
    assert len(listed) == 1
    assert listed[0]["kind"] == "conflicting"


def test_uncertainty_create_rejects_invalid_kind(tools, fresh_case_with_session):
    """非法 kind 在 Pydantic Literal 阶段被拦。"""
    fid = _fact(tools, fresh_case_with_session)
    result = tools["uncertainty_create"](
        kind="bogus_kind", target_type="fact", target_id=fid,
    )
    assert result["error"] == "invalid_input"


def test_uncertainty_by_kind_aggregates(tools, fresh_case_with_session):
    fid1 = _fact(tools, fresh_case_with_session)
    eid = tools["node_create"](type="company_listed", name="B")["node_id"]
    f2 = tools["fact_upsert"](entity_id=eid, metric="net_profit", period="2023", value=1e9)
    tools["uncertainty_create"](
        kind="conflicting", target_type="fact", target_id=fid1, detail="x"
    )
    tools["uncertainty_create"](
        kind="conflicting", target_type="fact", target_id=f2["fact_id"], detail="y"
    )
    tools["uncertainty_create"](
        kind="unverified", target_type="fact", target_id=fid1, detail="z"
    )
    conflicting = tools["uncertainty_by_kind"](kind="conflicting")
    unverified = tools["uncertainty_by_kind"](kind="unverified")
    assert len(conflicting) == 2
    assert len(unverified) == 1


def test_uncertainty_severity_bounds(tools, fresh_case_with_session):
    """severity 越界（>1 或 <0）应被 Pydantic 拒绝。"""
    fid = _fact(tools, fresh_case_with_session)
    too_high = tools["uncertainty_create"](
        kind="conflicting", target_type="fact", target_id=fid, severity=1.5
    )
    too_low = tools["uncertainty_create"](
        kind="conflicting", target_type="fact", target_id=fid, severity=-0.1
    )
    assert too_high["error"] == "invalid_input"
    assert too_low["error"] == "invalid_input"
