"""v0.6 归并规则测试。

覆盖:
- node_merge 新参数(evidence_signals / identity_edge_id)向后兼容
- bfs_enqueue canonical_id 自动重定向
- merge_seed.py 三层规则(strong / mid / weak)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# 让测试能 import skill scripts
SKILL_SCRIPTS = Path(__file__).resolve().parents[2] / "skill" / "fundamental-research" / "scripts"
sys.path.insert(0, str(SKILL_SCRIPTS))

from investigation_graph.db import db_connection  # noqa: E402


# ---------------------------------------------------------------------------
# node_merge 新参数测试
# ---------------------------------------------------------------------------


def test_node_merge_with_evidence_signals(tools, fresh_case_with_session):
    """传 evidence_signals,断言 merge_history.evidence_snapshot 含信号 + identity_evidence 写入。"""
    a = tools["node_create"](type="company_private", name="X公司")
    b = tools["node_create"](type="company_private", name="X公司")
    result = tools["node_merge"](
        node_ids=[a["node_id"], b["node_id"]],
        reason="name_plus_metadata_match",
        evidence_signals=[
            {"signal": "name", "value": "X公司", "weight": "medium"},
            {"signal": "legal_representative", "value": "张三", "weight": "medium"},
        ],
    )
    assert "error" not in result
    assert result["identity_edge_id"] is not None

    # 检查 merge_history.evidence_snapshot 有内容
    with db_connection() as db:
        row = db.execute(
            "SELECT evidence_snapshot, identity_edge_id FROM merge_history WHERE id = ?",
            (result["merge_history_id"],),
        ).fetchone()
        snapshot = json.loads(row["evidence_snapshot"])
        assert "signals" in snapshot
        assert len(snapshot["signals"]) == 2
        assert row["identity_edge_id"] == result["identity_edge_id"]

        # identity_evidence 表写了 2 条
        ev_count = db.execute(
            "SELECT COUNT(*) AS c FROM identity_evidence WHERE identity_edge_id = ?",
            (result["identity_edge_id"],),
        ).fetchone()["c"]
        assert ev_count == 2


def test_node_merge_with_identity_edge_id(tools, fresh_case_with_session):
    """传 identity_edge_id,从 identity_evidence 表拉证据填 snapshot。"""
    a = tools["node_create"](type="company_private", name="Y公司")
    b = tools["node_create"](type="company_private", name="Y公司")
    # 先建 identity_edge + 写 2 条 evidence
    edge = tools["identity_edge_create"](
        node_a_id=a["node_id"], node_b_id=b["node_id"], match_basis="multi_field_match"
    )
    tools["identity_edge_update"](
        identity_edge_id=edge["edge_id"],
        evidence_entry={
            "signal_name": "shared_subsidiary",
            "signal_value": "Z子公司",
            "direction": "supporting",
            "weight": "high",
        },
        verification_status="verified",
    )

    # 再 merge,关联该 edge
    result = tools["node_merge"](
        node_ids=[a["node_id"], b["node_id"]],
        reason="identity_judge_confirmed",
        identity_edge_id=edge["edge_id"],
    )
    assert "error" not in result
    assert result["identity_edge_id"] == edge["edge_id"]

    with db_connection() as db:
        row = db.execute(
            "SELECT evidence_snapshot, identity_edge_id FROM merge_history WHERE id = ?",
            (result["merge_history_id"],),
        ).fetchone()
        snapshot = json.loads(row["evidence_snapshot"])
        assert snapshot["identity_edge_id"] == edge["edge_id"]
        assert len(snapshot["signals_from_evidence_table"]) == 1


def test_node_merge_backward_compat(tools, fresh_case_with_session):
    """旧调用方式(reason="" / 无新参数)仍工作,evidence_snapshot='{}' 或含空 dict。"""
    a = tools["node_create"](type="company_private", name="A")
    b = tools["node_create"](type="company_private", name="A")
    result = tools["node_merge"](node_ids=[a["node_id"], b["node_id"]])
    assert "error" not in result
    assert result["merged_node_id"] == a["node_id"]

    with db_connection() as db:
        row = db.execute(
            "SELECT evidence_snapshot, identity_edge_id FROM merge_history WHERE id = ?",
            (result["merge_history_id"],),
        ).fetchone()
        snapshot = json.loads(row["evidence_snapshot"])
        assert snapshot == {}  # 向后兼容:空 dict
        assert row["identity_edge_id"] is None


def test_node_merge_invalid_reason(tools, fresh_case_with_session):
    """reason 不在枚举内,返回结构化错误 + hint。"""
    a = tools["node_create"](type="company_private", name="A")
    b = tools["node_create"](type="company_private", name="A")
    result = tools["node_merge"](
        node_ids=[a["node_id"], b["node_id"]], reason="随便写的"
    )
    assert result["error"] == "invalid_input"
    assert "reason" in result["detail"]
    assert "hint" in result


# ---------------------------------------------------------------------------
# bfs_enqueue canonical_id 重定向测试
# ---------------------------------------------------------------------------


def test_bfs_enqueue_redirects_canonical(tools, fresh_case_with_session):
    """被吸收的 node 入队时自动重定向到主节点。"""
    a = tools["node_create"](type="company_private", name="A")
    b = tools["node_create"](type="company_private", name="A")
    tools["node_merge"](node_ids=[a["node_id"], b["node_id"]], reason="usci_match")

    # 尝试把 b(已被吸收)入队 → 应重定向到 a
    result = tools["bfs_enqueue"](node_id=b["node_id"], round=1)
    assert result["created"] is True
    assert any("重定向" in w for w in result.get("warnings", []))

    # bfs_queue 表里实际入队的是 a
    with db_connection() as db:
        row = db.execute(
            "SELECT node_id FROM bfs_queue WHERE id = ?", (result["queue_id"],)
        ).fetchone()
        assert row["node_id"] == a["node_id"]


def test_bfs_enqueue_parent_redirects(tools, fresh_case_with_session):
    """parent_node_id 是被吸收 node 时也重定向。"""
    a = tools["node_create"](type="company_listed", name="母公司")
    b = tools["node_create"](type="company_listed", name="母公司")
    tools["node_merge"](node_ids=[a["node_id"], b["node_id"]], reason="usci_match")

    c = tools["node_create"](type="company_private", name="子公司")
    result = tools["bfs_enqueue"](
        node_id=c["node_id"], round=1, parent_node_id=b["node_id"]
    )
    assert result["created"] is True
    # parent_node_id 在表里应是 a(主节点)
    with db_connection() as db:
        row = db.execute(
            "SELECT parent_node_id FROM bfs_queue WHERE id = ?", (result["queue_id"],)
        ).fetchone()
        assert row["parent_node_id"] == a["node_id"]


# ---------------------------------------------------------------------------
# merge_seed.py 三层规则测试
# ---------------------------------------------------------------------------


def test_merge_seed_strong(tools, fresh_case_with_session, monkeypatch):
    """USCI 一致的两 node → merge_seed 标 strong 并执行 merge。"""
    import merge_seed

    a = tools["node_create"](type="company_private", name="X", usci="91110000ABC")
    b = tools["node_create"](type="company_private", name="X 别名", usci="91110000ABC")

    result = merge_seed.run_merge(scope="all", dry_run=False)
    assert len(result["strong"]) == 1
    # SQL 用 a.id < b.id 保证不重复,所以 {a, b} 顺序可能反转
    assert {result["strong"][0]["a"], result["strong"][0]["b"]} == {a["node_id"], b["node_id"]}

    # tool_calls 应有 1 条 strong 调用,无 error,merged/absorbed 各 1
    assert len(result["tool_calls"]) == 1
    call = result["tool_calls"][0]
    assert call["layer"] == "strong"
    assert "error" not in call["result"]
    merged_id = call["result"]["merged_node_id"]
    absorbed_ids = call["result"]["absorbed_node_ids"]
    assert merged_id in {a["node_id"], b["node_id"]}
    assert len(absorbed_ids) == 1
    assert absorbed_ids[0] in {a["node_id"], b["node_id"]}
    assert merged_id != absorbed_ids[0]


def test_merge_seed_mid(tools, fresh_case_with_session):
    """同名 + 同 type ∈ allow + metadata 重叠 → merge_seed 标 mid。"""
    import merge_seed

    a = tools["node_create"](
        type="company_private",
        name="牧原实业",
        metadata={"legal_representative": "秦英林", "registered_address": "河南南阳"},
    )
    b = tools["node_create"](
        type="company_private",
        name="牧原实业",
        metadata={"legal_representative": "秦英林"},
    )

    result = merge_seed.run_merge(scope="all", dry_run=True)
    # 至少 1 个 mid(可能 strong 为 0 因无 USCI)
    assert len(result["mid"]) >= 1
    # weak 应不含 a-b 对(已被 mid 覆盖)
    ab_in_weak = any(
        {e["a"], e["b"]} == {a["node_id"], b["node_id"]} for e in result["weak"]
    )
    assert not ab_in_weak


def test_merge_seed_weak_excludes_financial(tools, fresh_case_with_session):
    """type=financial_institution 同名 → 标 weak(不 merge)。"""
    import merge_seed

    a = tools["node_create"](type="financial_institution", name="中信建投")
    b = tools["node_create"](type="financial_institution", name="中信建投")

    result = merge_seed.run_merge(scope="all", dry_run=True)
    # strong/mid 都不应包含 a-b(因为 financial_institution 不在 MID_MATCH_ALLOWED_TYPES)
    ab_in_strong = any(
        {e["a"], e["b"]} == {a["node_id"], b["node_id"]} for e in result["strong"]
    )
    ab_in_mid = any(
        {e["a"], e["b"]} == {a["node_id"], b["node_id"]} for e in result["mid"]
    )
    ab_in_weak = any(
        {e["a"], e["b"]} == {a["node_id"], b["node_id"]} for e in result["weak"]
    )
    assert not ab_in_strong
    assert not ab_in_mid
    assert ab_in_weak  # 应该走 weak


def test_merge_seed_dry_run_no_write(tools, fresh_case_with_session):
    """--dry-run 不写库,只输出对数。"""
    import merge_seed

    a = tools["node_create"](type="company_private", name="X", usci="U1")
    b = tools["node_create"](type="company_private", name="X", usci="U1")

    result = merge_seed.run_merge(scope="all", dry_run=True)
    assert len(result["strong"]) == 1
    assert result["tool_calls"] == []  # dry-run 模式不应有工具调用

    # 验证 b 没有被 canonical 标记
    fetched_b = tools["node_get"](node_id=b["node_id"])
    assert fetched_b["canonical_id"] is None
