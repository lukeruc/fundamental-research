"""gaps 工具测试。"""

from __future__ import annotations


def test_gap_create_with_entity(tools, fresh_case_with_session):
    eid = tools["node_create"](type="company_listed", name="A")["node_id"]
    result = tools["gap_create"](
        entity_id=eid, expected_field="auditor_opinion_type", reason="not_found",
        detail="2022 年报未找到 audit_report 章节", severity="high",
    )
    assert result["gap_id"]
    listed = tools["gap_list"](entity_id=eid)
    assert len(listed) == 1
    assert listed[0]["reason"] == "not_found"


def test_gap_create_global(tools, fresh_case_with_session):
    """entity_id 为 None 的全局缺口。"""
    result = tools["gap_create"](
        expected_field="industry_classification", reason="access_denied",
        detail="申万接口未授权",
    )
    assert result["entity_id"] is None


def test_gap_create_rejects_invalid_reason(tools, fresh_case_with_session):
    """非法 reason 在 Pydantic Literal 阶段被拦，返回 invalid_input。"""
    result = tools["gap_create"](
        expected_field="x", reason="bogus_reason"
    )
    assert result["error"] == "invalid_input"


def test_gap_list_filter_by_reason(tools, fresh_case_with_session):
    tools["gap_create"](expected_field="a", reason="not_found")
    tools["gap_create"](expected_field="b", reason="access_denied")
    tools["gap_create"](expected_field="c", reason="not_found")
    hits = tools["gap_list"](reason="not_found")
    assert len(hits) == 2


def test_gap_update(tools, fresh_case_with_session):
    g = tools["gap_create"](expected_field="x", reason="not_found")
    updated = tools["gap_update"](gap_id=g["gap_id"], severity="high", detail="升级严重度")
    assert updated["severity"] == "high"
    assert updated["detail"] == "升级严重度"


def test_gap_update_rejects_invalid_reason(tools, fresh_case_with_session):
    """非法 reason 在 Pydantic Literal 阶段被拦。"""
    g = tools["gap_create"](expected_field="x", reason="not_found")
    result = tools["gap_update"](gap_id=g["gap_id"], reason="bogus")
    assert result["error"] == "invalid_input"
