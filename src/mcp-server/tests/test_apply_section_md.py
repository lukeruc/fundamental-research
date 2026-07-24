"""apply_section_md 测试:覆盖 md 解析、7 种 op、ref、source_chain 注入、词表拒绝。"""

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
        register_bfs_tools,
        register_edge_tools,
        register_event_tools,
        register_fact_tools,
        register_gap_tools,
        register_graph_tools,
        register_identity_tools,
        register_node_tools,
        register_report_tools,
        register_session_tools,
        register_uncertainty_tools,
    )
    mcp = FastMCP("test")
    for r in [
        register_session_tools, register_node_tools, register_edge_tools, register_graph_tools,
        register_identity_tools, register_report_tools, register_fact_tools, register_event_tools,
        register_gap_tools, register_uncertainty_tools, register_bfs_tools,
    ]:
        r(mcp)
    return {n: t.fn for n, t in mcp._tool_manager._tools.items()}


def _write_md(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Markdown 解析
# ---------------------------------------------------------------------------


def test_parse_frontmatter(apply):
    text = """---
section: test
entity_id: abc123
source_chain_template:
  source_name: test-source
---

## operations

### node · person · 张三 · ref=p1
- name: 张三
"""
    parsed = apply.parse_op_md(text)
    assert parsed["frontmatter"]["section"] == "test"
    assert parsed["frontmatter"]["entity_id"] == "abc-123"[:0] + "abc123"
    assert parsed["frontmatter"]["source_chain_template"]["source_name"] == "test-source"
    assert len(parsed["operations"]) == 1
    assert parsed["operations"][0]["op_type"] == "node"
    assert parsed["operations"][0]["primary_arg"] == "person"
    assert parsed["operations"][0]["result_ref"] == "p1"


def test_parse_op_heading_variants(apply):
    """op 标题的多种合法形式。"""
    text = """## operations

### node · company_private · 牧原集团 · ref=s1
- name: A

### edge · equity_control
- from: s1
- to: root

### fact · revenue · 2025
- entity: root

### gap · not_found
- expected_field: x

### uncertainty · extract_low_confidence
- target: x

### identity · usci_match
- node_a: a
- node_b: b
"""
    parsed = apply.parse_op_md(text)
    ops = parsed["operations"]
    assert len(ops) == 6
    assert [o["op_type"] for o in ops] == ["node", "edge", "fact", "gap", "uncertainty", "identity"]
    assert ops[0]["primary_arg"] == "company_private"
    assert ops[0]["result_ref"] == "s1"
    assert ops[1]["primary_arg"] == "equity_control"
    assert ops[1]["result_ref"] is None
    assert ops[2]["primary_arg"] == "revenue"
    assert ops[3]["primary_arg"] == "not_found"
    assert ops[4]["primary_arg"] == "extract_low_confidence"
    assert ops[5]["primary_arg"] == "usci_match"


def test_parse_nested_fields(apply):
    """params 嵌套列表解析(parse_op_md 阶段是 list,执行时归一化为 dict)。"""
    text = """## operations

### edge · equity_control
- from: s1
- to: root
- params:
    - stake_pct: 0.537
    - shares_held: 1000000
"""
    parsed = apply.parse_op_md(text)
    fields = parsed["operations"][0]["fields"]
    assert fields["from"] == "s1"
    assert fields["to"] == "root"
    # parse 阶段 params 是 list of dict;_normalize_yaml_scalars 归一化为 dict
    assert isinstance(fields["params"], list)
    # 归一化后是合并 dict
    normalized = apply._normalize_yaml_scalars(fields)
    assert normalized["params"]["stake_pct"] == 0.537
    assert normalized["params"]["shares_held"] == 1000000


def test_parse_no_operations_section(apply):
    text = """---
section: test
---

some text without operations section
"""
    parsed = apply.parse_op_md(text)
    assert parsed["operations"] == []


# ---------------------------------------------------------------------------
# op 执行 + ref 系统
# ---------------------------------------------------------------------------


def test_node_create_with_ref_then_edge_uses_ref(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="母公司")["node_id"]
    md = f"""---
section: shareholders
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### node · company_private · 股东A · ref=sh_a
- name: 股东A

### edge · equity_control
- from: sh_a
- to: root
- params:
    - stake_pct: 0.5
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 2
    assert result["failed"] == 0
    assert "sh_a" in result["refs"]
    assert result["refs"]["root"] == root

    # edge 真的建到 root 与 sh_a 之间
    from investigation_graph.db import db_connection
    with db_connection() as db:
        rows = db.execute(
            "SELECT source_id, target_id, type FROM edges WHERE type='equity_control'"
        ).fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert {row["source_id"], row["target_id"]} == {root, result["refs"]["sh_a"]}


def test_unresolved_ref_recorded(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### edge · equity_control
- from: ghost
- to: root
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 0
    assert result["failed"] == 1


# ---------------------------------------------------------------------------
# source_chain 自动注入
# ---------------------------------------------------------------------------


def test_source_chain_template_injected(apply, tools, fresh_case_with_session):
    md = """---
section: test
source_chain_template:
  source_name: test-source
  source_reliability: B
---

## operations

### node · person · 张三 · ref=p1
- name: 张三
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 1
    new_id = result["refs"]["p1"]

    from investigation_graph.db import db_connection
    with db_connection() as db:
        sc = db.execute(
            "SELECT source_name, source_reliability FROM source_chains WHERE target_id=?",
            (new_id,),
        ).fetchone()
    assert sc["source_name"] == "test-source"
    assert sc["source_reliability"] == "B"


def test_source_chain_not_injected_for_gap(apply, tools, fresh_case_with_session):
    """gap_create 不接受 source_chain_entry,应跳过注入不报错。"""
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### gap · not_found
- expected_field: x
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 1
    assert result["failed"] == 0


# ---------------------------------------------------------------------------
# 词表拒绝
# ---------------------------------------------------------------------------


def test_invalid_metric_other_ops_continue(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### fact · gross_margin · 2025
- entity: root
- value: 0.5

### fact · revenue · 2025
- entity: root
- value: 10000000000
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 1
    assert result["failed"] == 1
    assert result["errors"][0]["code"] == "invalid_metric"


# ---------------------------------------------------------------------------
# 全 op 类型覆盖
# ---------------------------------------------------------------------------


def test_all_op_types(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### node · company_private · 子公司A · ref=sub
- name: 子公司A

### edge · equity_control
- from: root
- to: sub
- params:
    - stake_pct: 0.7

### fact · revenue · 2025
- entity: root
- value: 10000000000
- unit: CNY

### event · announcement · 分红
- at: 2025-12-31
- primary_entity: root
- summary: 2025 年度分红方案

### gap · not_found
- expected_field: x

### fact · net_profit · 2025
- entity: root
- value: 1000000000

### uncertainty · extract_low_confidence
- target_type: fact
- target: root
- detail: 测试

### identity · name_match
- node_a: root
- node_b: sub
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)

    assert result["succeeded"] == 8, f"errors: {result['errors']}"
    assert result["failed"] == 0


# ---------------------------------------------------------------------------
# 目录批量
# ---------------------------------------------------------------------------


def test_apply_input_directory(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md_template = """---
section: {section}
entity_id: %s
source_chain_template:
  source_name: test-source
---

## operations

### node · person · {name} · ref=p1
- name: {name}
""" % root
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _write_md(d, "01.md", md_template.format(section="a", name="张三"))
        _write_md(d, "02.md", md_template.format(section="b", name="李四"))
        results = apply.apply_input(d, tools)

    assert len(results) == 2
    assert all(r["succeeded"] == 1 for r in results)


# ---------------------------------------------------------------------------
# 错误处理
# ---------------------------------------------------------------------------


def test_no_frontmatter(apply, tools, fresh_case_with_session):
    md = """## operations

### node · person · 张三
- name: 张三
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)
    assert result["error"] == "no_frontmatter"


def test_invalid_op_heading_skipped(apply, tools, fresh_case_with_session):
    root = tools["node_create"](type="company_listed", name="X")["node_id"]
    md = f"""---
section: test
entity_id: {root}
source_chain_template:
  source_name: test-source
---

## operations

### bogus_op · xxx
- name: y

### node · person · 张三 · ref=p1
- name: 张三
"""
    with tempfile.TemporaryDirectory() as td:
        mp = _write_md(Path(td), "op.md", md)
        result = apply.apply_md_file(mp, tools)
    # 第一个 op 解析为 _invalid,失败;第二个成功
    assert result["succeeded"] == 1
    assert result["failed"] == 1
