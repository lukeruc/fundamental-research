"""工具层异常处理 + 字段归一化 + 别名/白名单 专项测试(v0.5 重构)。

测试目标:确认硬约束集中在 MCP 工具层(通过 _common.with_hard_constraints 装饰器),
任何调用方都自动享受同一套保护——不需要 apply_section_md 做兜底。

每个测试直接调工具层 fn(不经 apply_section_md),验证:
- 字段笔误自动转换 + warning
- 未知字段剥离 + warning
- 数字字符串归一化(usci 等)
- 缺必填字段返回结构化 {error, detail, hint}
- 派生 metric 拒绝 + hint
"""

from __future__ import annotations

import pytest


@pytest.fixture
def tools():
    """构建测试用 FastMCP + tools 字典(全部工具)。"""
    from mcp.server import FastMCP
    from investigation_graph.server import (
        register_bfs_tools, register_edge_tools, register_event_tools, register_fact_tools,
        register_gap_tools, register_graph_tools, register_identity_tools, register_node_tools,
        register_report_tools, register_session_tools, register_uncertainty_tools,
    )
    mcp = FastMCP("test")
    for r in [register_session_tools, register_node_tools, register_edge_tools, register_graph_tools,
              register_identity_tools, register_report_tools, register_fact_tools, register_event_tools,
              register_gap_tools, register_uncertainty_tools, register_bfs_tools]:
        r(mcp)
    return {n: t.fn for n, t in mcp._tool_manager._tools.items()}


# ---------------------------------------------------------------------------
# 字段别名转换(工具层做,不经 apply_section_md)
# ---------------------------------------------------------------------------


def test_source_chain_alias_converted_at_tool_layer(tools, fresh_case_with_session):
    """工具层自动把 source_chain(笔误)转成 source_chain_entry。"""
    result = tools["node_create"](
        type="person",
        name="张三",
        source_chain={"source_name": "direct-call"},  # 笔误字段
    )
    assert "error" not in result
    assert "warnings" in result
    assert any("source_chain" in w for w in result["warnings"])

    # source_chain_entry 应被填入 op 字段值
    from investigation_graph.db import db_connection
    with db_connection() as db:
        sc = db.execute(
            "SELECT source_name FROM source_chains WHERE target_id=?", (result["node_id"],)
        ).fetchone()
    assert sc["source_name"] == "direct-call"


# ---------------------------------------------------------------------------
# 未知字段剥离(工具层做)
# ---------------------------------------------------------------------------


def test_unknown_field_dropped_at_tool_layer(tools, fresh_case_with_session):
    """工具层基于 Pydantic Input 类的 model_fields 剥离未知字段。"""
    result = tools["node_create"](
        type="person",
        name="张三",
        bogus_field="should_be_dropped",
        another_unknown=12345,
    )
    assert "error" not in result
    assert "warnings" in result
    assert any("bogus_field" in w for w in result["warnings"])
    assert any("another_unknown" in w for w in result["warnings"])


# ---------------------------------------------------------------------------
# 字符串归一化(工具层做)
# ---------------------------------------------------------------------------


def test_usci_int_normalized_at_tool_layer(tools, fresh_case_with_session):
    """usci 字段若是 int(数字开头未引号),工具层自动转 str。"""
    result = tools["node_create"](
        type="company_listed",
        name="测试公司",
        usci=914113001234567890,  # 纯数字 int(虚构)
    )
    # 不会因类型不匹配报 invalid_input
    assert "error" not in result
    # usci 字段被归一化为 str
    new_id = result["node_id"]
    from investigation_graph.db import db_connection
    with db_connection() as db:
        row = db.execute("SELECT usci FROM nodes WHERE id=?", (new_id,)).fetchone()
    assert row["usci"] == "914113001234567890"


def test_usci_pure_int_normalized_correctly(tools, fresh_case_with_session):
    """usci 是纯数字 int 时,自动转 str 入库。"""
    result = tools["node_create"](
        type="company_listed",
        name="测试公司",
        usci=914113001234567890,  # 纯数字 int(虚构)
    )
    assert "error" not in result
    from investigation_graph.db import db_connection
    with db_connection() as db:
        row = db.execute("SELECT usci FROM nodes WHERE id=?", (result["node_id"],)).fetchone()
    assert row["usci"] == "914113001234567890"  # str,不是 int


def test_event_at_date_normalized(tools, fresh_case_with_session):
    """event 的 at 字段若是 date 对象,自动转 ISO str。"""
    from datetime import date
    root = tools["node_create"](type="company_listed", name="X")
    result = tools["event_create"](
        at=date(2025, 12, 31),  # date 对象
        type="announcement",
        primary_entity_id=root["node_id"],
        summary="测试",
    )
    assert "error" not in result
    from investigation_graph.db import db_connection
    with db_connection() as db:
        row = db.execute("SELECT at FROM events WHERE id=?", (result["event_id"],)).fetchone()
    assert row["at"] == "2025-12-31"


# ---------------------------------------------------------------------------
# 缺必填字段 → 结构化错误 + hint
# ---------------------------------------------------------------------------


def test_node_create_missing_name_returns_structured_error(tools, fresh_case_with_session):
    """node_create 缺 name → invalid_input + hint 指明 name 字段。"""
    result = tools["node_create"](type="person")  # 缺 name
    assert result["error"] == "invalid_input"
    assert "name" in result["detail"].lower() or "name" in str(result).lower()
    assert "hint" in result
    assert "name" in result["hint"]


def test_gap_create_missing_expected_field_returns_hint(tools, fresh_case_with_session):
    """gap_create 缺 expected_field → invalid_input + hint。"""
    result = tools["gap_create"](reason="not_found")  # 缺 expected_field
    assert result["error"] == "invalid_input"
    assert "expected_field" in result["hint"]


def test_fact_upsert_missing_period_returns_hint(tools, fresh_case_with_session):
    """fact_upsert 缺 period → invalid_input + hint。"""
    root = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=root["node_id"], metric="revenue", value=1e10  # 缺 period
    )
    assert result["error"] == "invalid_input"
    assert "period" in result["hint"]


# ---------------------------------------------------------------------------
# 派生量拒绝 + hint
# ---------------------------------------------------------------------------


def test_fact_upsert_derived_metric_returns_hint(tools, fresh_case_with_session):
    """fact_upsert 写 gross_margin → invalid_metric + hint 建议 custom_。"""
    root = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=root["node_id"], metric="gross_margin", period="2025", value=0.91,
    )
    assert result["error"] == "invalid_metric"
    # detail 含派生量提示
    assert "派生" in result["detail"] or "derived" in result["detail"].lower()


# ---------------------------------------------------------------------------
# 工具层异常不漏 raw 异常
# ---------------------------------------------------------------------------


def test_internal_sqlite_error_returns_structured(tools, fresh_case_with_session):
    """构造一个会让 INSERT 失败的场景(如外键引用不存在的 entity),返回结构化错误。"""
    result = tools["fact_upsert"](
        entity_id="nonexistent-node-id",
        metric="revenue",
        period="2025",
        value=1e10,
    )
    # 应返回 invalid_reference,而不是 raw sqlite3 异常
    assert result["error"] == "invalid_reference"
    assert "nonexistent-node-id" in result["detail"]
    assert "hint" in result  # 工具层基于 error code 加 hint


# ---------------------------------------------------------------------------
# warnings 字段在成功路径加入
# ---------------------------------------------------------------------------


def test_warnings_field_in_successful_result(tools, fresh_case_with_session):
    """成功的 op 也能带 warnings(若有字段转换)。"""
    result = tools["node_create"](
        type="person",
        name="张三",
        source_chain={"source_name": "test"},  # 笔误触发 warning
    )
    assert "error" not in result
    assert "warnings" in result
    assert isinstance(result["warnings"], list)
    assert len(result["warnings"]) >= 1
