"""apply_section_md 鲁棒性测试:字段别名、白名单过滤、错误反馈(问题 5+6)。"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "skill" / "fundamental-research" / "scripts"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "apply_section_md", SCRIPTS_DIR / "apply_section_md.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["apply_section_md"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def apply():
    return _load_module()


@pytest.fixture
def tools():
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


def _write_md(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 问题 5 修复:字段别名 + 白名单过滤
# ---------------------------------------------------------------------------


def test_source_chain_alias_converted_to_source_chain_entry(apply, tools, fresh_case_with_session):
    """op 里写错字段名 `source_chain`(应是 source_chain_entry)→ 脚本自动转换。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: explicit-template
---

## operations

### node · person · 张三 · ref=p1
- name: 张三
- source_chain:
    - source_name: from-op-field
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    # op 应该成功,因为 source_chain 别名转换后是合法 source_chain_entry
    assert result["succeeded"] == 1
    assert result["failed"] == 0
    # 至少有 1 个 warning(字段别名转换)
    alias_warnings = [w for w in result["warnings"] if "source_chain" in w["message"] or "别名" in w["message"]]
    assert len(alias_warnings) >= 1

    # source_chain_entry 应被注入(从 template 或 op 字段转换来的)
    new_id = result["refs"]["p1"]
    from investigation_graph.db import db_connection
    with db_connection() as db:
        sc = db.execute(
            "SELECT source_name FROM source_chains WHERE target_id=?", (new_id,)
        ).fetchone()
    # 注入的是 op 字段里的 "from-op-field"(别名转换后覆盖了 template)
    assert sc["source_name"] == "from-op-field"


def test_unknown_field_dropped_with_warning(apply, tools, fresh_case_with_session):
    """op 里写工具不认识的字段 → 剥离 + warning,op 仍成功。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test
---

## operations

### node · person · 张三 · ref=p1
- name: 张三
- bogus_field: should_be_dropped
- another_unknown: 12345
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 1
    assert result["failed"] == 0
    # warnings 里应包含剥离日志
    drop_warnings = [w for w in result["warnings"] if "剥离" in w["message"] or "bogus_field" in w["message"]]
    assert len(drop_warnings) >= 2  # bogus_field + another_unknown


def test_source_chain_no_longer_crashes_subsequent_ops(apply, tools, fresh_case_with_session):
    """回归问题 5 场景:subsidiaries.md 每个 op 都写 source_chain,不应再有失败。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: subsidiaries
entity_id: {root}
source_chain_template:
  source_name: test
---

## operations

### node · company_private · 子公司A · ref=sub1
- name: 子公司A
- source_chain:
    - source_name: sub1-source

### edge · equity_control
- from: root
- to: sub1
- source_chain:
    - source_name: edge-source

### node · company_private · 子公司B · ref=sub2
- name: 子公司B
- source_chain:
    - source_name: sub2-source
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 3, f"errors: {result['errors']}"
    assert result["failed"] == 0


# ---------------------------------------------------------------------------
# 问题 6 修复:错误反馈友好(detail + hint)
# ---------------------------------------------------------------------------


def test_error_feedback_contains_hint(apply, tools, fresh_case_with_session):
    """op 缺必填字段 → 错误含 hint 字段。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    # gap op 缺 expected_field
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test
---

## operations

### gap · not_found

"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["failed"] >= 1
    err = result["errors"][0]
    # err 应该有 hint 字段
    assert "hint" in err
    assert "expected_field" in err["hint"]


def test_error_full_detail_not_truncated(apply, tools, fresh_case_with_session):
    """apply_md_file 返回的 errors 不被截断(完整 detail 保留)。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test
---

## operations

### fact · gross_margin · 2025
- entity: root
- value: 0.91
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    err = result["errors"][0]
    assert err["code"] == "invalid_metric"
    # detail 包含完整描述
    assert "派生量" in err["detail"] or "derived" in err["detail"].lower()
    assert "hint" in err
    assert "core" in err["hint"] or "extensions" in err["hint"]


def test_warnings_included_in_result(apply, tools, fresh_case_with_session):
    """warnings 字段在 result 里(不只是 stderr)。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test
---

## operations

### node · person · 张三
- name: 张三
- bogus_field: x
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert "warnings" in result
    assert len(result["warnings"]) >= 1
    assert "bogus_field" in result["warnings"][0]["message"]
