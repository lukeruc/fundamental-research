"""apply_section_md.py —— 把 integration-analyst 输出的 op Markdown 批量应用到图谱。

工作流:
1. integration-analyst 读章节抽取 md → 输出符合 references/operations-md-template.md 的 op md
2. 主 agent 用本脚本批量入库(md 作为 --input 参数)

## 工作界面(v0.5 重构后)

本脚本只做"工作流编排 + 输入侧软规整",**不做硬约束**。所有硬约束在 MCP 工具层
(详见 `data-model.md` §一原则 4 + `tools/_common.py`):

- 字段别名转换(笔误兜底)→ 工具层
- 字段白名单(剥离未知字段)→ 工具层
- 强制字符串字段归一化 → 工具层
- Pydantic 类型校验 → 工具层
- 词表三层校验 → 工具层
- raw 异常 → 结构化 {error, detail, hint} → 工具层

本脚本保留:
- md 解析(YAML frontmatter + op 三级标题 + 字段列表)
- ref 系统(`result_ref` 声明 + `*_ref` 字段引用解析)
- source_chain 自动注入(从 frontmatter `source_chain_template`)
- YAML 标量归一化(date / period 等)
- warnings 透传(从工具层 result.warnings 加到 summary)
- 错误透传(从工具层 result.error/detail/hint 加到 summary)

CLI:
    conda run -n invest python src/skill/fundamental-research/scripts/apply_section_md.py \\
        --case-path <案件目录> \\
        --input <单 md 文件或包含多个 md 的目录>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from investigation_graph.db import NoActiveCaseError, get_active_case
from investigation_graph.server import mcp

# 默认 source_chain 字段(若 md frontmatter 未声明 source_chain_template)
DEFAULT_SOURCE_CHAIN_TEMPLATE = {
    "source_name": "unknown",
    "source_type": "web_search",
    "source_reliability": "X",
    "info_credibility": "6",
}

# op 类型简称 → MCP 工具名 + 主参数字段(type/metric/reason/kind/match_basis)
OP_TYPE_MAP = {
    "node": ("node_create", "type"),
    "edge": ("edge_create", "type"),  # edge 标题第二段是 relation_type
    "fact": ("fact_upsert", "metric"),
    "event": ("event_create", "type"),
    "gap": ("gap_create", "reason"),
    "uncertainty": ("uncertainty_create", "kind"),
    "identity": ("identity_edge_create", None),  # 标题第二段是 match_basis,特殊处理
}

# 哪些 op 接受 source_chain_entry(只这些会被注入)
OPS_WITH_SOURCE_CHAIN = {"node_create", "edge_create", "fact_upsert", "event_create"}

# ref 字段映射:md 字段名 → 工具层字段名
# (md_field, tool_field)
REF_FIELDS = [
    ("from", "source_id"),
    ("to", "target_id"),
    ("entity", "entity_id"),
    ("primary_entity", "primary_entity_id"),
    ("target", "target_id"),  # uncertainty_create 用 target_id
    ("node_a", "node_a_id"),
    ("node_b", "node_b_id"),
]

# 三级标题正则
OP_HEADING_RE = re.compile(
    r"^###\s+(\w+)"  # op_type
    r"(?:\s*[·•]\s*([^·•]+?))?"  # 第二段(可选)
    r"(?:\s*[·•]\s*(.+?))?"  # 后续段(可选,用于描述/ref 提取)
    r"\s*$"
)
REF_TAG_RE = re.compile(r"\bref\s*=\s*([\w_]+)")


def _get_tool_fns() -> dict:
    return {name: t.fn for name, t in mcp._tool_manager._tools.items()}


# ---------------------------------------------------------------------------
# Markdown 解析
# ---------------------------------------------------------------------------


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """分离 YAML frontmatter 与正文。"""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm_text = text[3:end].strip()
    body = text[end + 4:].lstrip("\n")
    try:
        fm = yaml.safe_load(fm_text) or {}
    except yaml.YAMLError:
        return {}, text
    return fm, body


def _parse_op_heading(line: str) -> dict | None:
    """解析三级标题。"""
    m = OP_HEADING_RE.match(line)
    if not m:
        return None
    op_type = m.group(1).strip().lower()
    second = (m.group(2) or "").strip()
    rest = m.group(3) or ""

    ref_match = REF_TAG_RE.search(rest)
    result_ref = ref_match.group(1) if ref_match else None

    # 从 rest 里提取第三段(用于 fact period 自动注入)
    title_third = None
    if rest:
        rest_no_ref = REF_TAG_RE.sub("", rest).strip().rstrip("·").strip()
        if rest_no_ref:
            parts = [p.strip() for p in rest_no_ref.split("·") if p.strip()]
            if parts:
                title_third = parts[0]

    if op_type not in OP_TYPE_MAP:
        return None

    primary_arg = None
    if op_type == "edge":
        primary_arg = second or None
    elif op_type == "identity":
        primary_arg = second or "name_match"
    elif op_type in {"node", "fact", "event", "gap", "uncertainty"}:
        primary_arg = second or None

    return {
        "op_type": op_type,
        "primary_arg": primary_arg,
        "title_third": title_third,
        "result_ref": result_ref,
    }


def _parse_field_lines(lines: list[str]) -> dict:
    """解析字段列表(YAML 子集)。"""
    if not lines:
        return {}
    cleaned: list[str] = []
    for ln in lines:
        if not ln.strip():
            continue
        stripped = ln.lstrip()
        indent = len(ln) - len(stripped)
        if stripped.startswith("- ") and indent == 0:
            cleaned.append(stripped[2:])
        elif stripped.startswith("-") and indent == 0:
            cleaned.append(stripped[1:].lstrip())
        else:
            cleaned.append(ln)
    yaml_text = "\n".join(cleaned)
    try:
        parsed = yaml.safe_load(yaml_text)
        if isinstance(parsed, dict):
            return parsed
        return {}
    except yaml.YAMLError:
        return {}


def _extract_operations(body: str) -> list[dict]:
    """从 body 中提取 ## operations 之后的 op 列表。"""
    lines = body.split("\n")
    ops_start = None
    for i, ln in enumerate(lines):
        if ln.strip().startswith("## operations"):
            ops_start = i + 1
            break
    if ops_start is None:
        return []

    ops: list[dict] = []
    current_op: dict | None = None
    current_fields_lines: list[str] = []

    def _flush():
        nonlocal current_op, current_fields_lines
        if current_op is not None:
            current_op["fields"] = _parse_field_lines(current_fields_lines)
            ops.append(current_op)
        current_op = None
        current_fields_lines = []

    for ln in lines[ops_start:]:
        if ln.startswith("### "):
            _flush()
            heading = _parse_op_heading(ln)
            if heading is None:
                current_op = {"op_type": "_invalid", "primary_arg": None, "result_ref": None, "_raw": ln}
            else:
                current_op = heading
        elif ln.startswith("## "):
            _flush()
            break
        elif current_op is not None:
            current_fields_lines.append(ln)

    _flush()
    return ops


def parse_op_md(md_text: str) -> dict:
    """完整解析 op md。"""
    fm, body = _split_frontmatter(md_text)
    ops = _extract_operations(body)
    return {"frontmatter": fm, "operations": ops}


def detect_format_errors(md_text: str) -> list[str]:
    """检测明显的格式错误(v0.5.1 起,问题 9)。

    返回错误描述列表,空列表表示通过。检测项:
    1. `### op-NNN:` 序号格式(应为 `### op_type · type · ...`)
    2. YAML 代码块包裹字段(应使用字段列表)

    检测到任一错误,apply_md_file 会 early abort 该文件(不尝试解析 op),
    避免产生大量 false-positive 失败淹没真实问题。
    """
    errors: list[str] = []
    # 检测 1:`### op-NNN` 或 `### op-NNN:` 序号格式
    if re.search(r"^###\s+op-\d+", md_text, re.MULTILINE):
        errors.append(
            "检测到 `### op-NNN` 序号格式,应为 `### op_type · type_or_metric · ref=xxx` 三级标题。"
            "详见 agents/integration-analyst.md 的标题格式正反对照。"
        )
    # 检测 2:YAML 代码块(```yaml ... ```)包裹字段
    if re.search(r"```ya?ml", md_text, re.IGNORECASE):
        errors.append(
            "检测到 YAML 代码块,op md 应使用字段列表(`- key: value`),不要用 yaml block。"
            "详见 operations-md-template.md 的 TL;DR。"
        )
    return errors


# ---------------------------------------------------------------------------
# op 转工具层入参(只做软规整,不做硬约束)
# ---------------------------------------------------------------------------


def _resolve_refs(fields: dict, refs: dict[str, str]) -> tuple[dict, list]:
    """把 md 字段里的 ref 值解析成真实 id。"""
    resolved = dict(fields)
    errors: list = []
    for md_field, tool_field in REF_FIELDS:
        if md_field not in resolved:
            continue
        val = resolved[md_field]
        if val is None:
            continue
        if isinstance(val, str) and val in refs:
            resolved[tool_field] = refs[val]
            del resolved[md_field]
        elif md_field != tool_field:
            resolved[tool_field] = val
            del resolved[md_field]
    # related 是列表字段
    if "related" in resolved:
        val = resolved["related"]
        if isinstance(val, list):
            new_list = []
            for item in val:
                if isinstance(item, str) and item in refs:
                    new_list.append(refs[item])
                else:
                    new_list.append(item)
            resolved["related_ids"] = new_list
            del resolved["related"]
    return resolved, errors


def _inject_source_chain(args: dict, template: dict, tool_name: str) -> tuple[dict, list[str]]:
    """注入 source_chain_template 作为 source_chain_entry,返回 (新 args, warnings)。

    若 op 显式声明 source_chain_entry,op 值优先(op 更具体)
    若 op 用了笔误 source_chain,apply 这里就地吸收并加 warning(工具层就不会再看到)
    否则注入 frontmatter 的 template
    """
    warnings: list[str] = []
    if tool_name not in OPS_WITH_SOURCE_CHAIN:
        return args, warnings
    out = dict(args)
    if "source_chain" in out and "source_chain_entry" not in out:
        warnings.append("字段别名转换: source_chain → source_chain_entry(apply 层就地吸收)")
        out["source_chain_entry"] = out["source_chain"]
        del out["source_chain"]
    if "source_chain_entry" not in out:
        out["source_chain_entry"] = dict(template)
    return out, warnings


def _normalize_yaml_scalars(args: dict) -> dict:
    """把 YAML 解析出的 date/datetime/int 等转成 str(部分场景需要)。

    注:其他强制 str 字段(usci / case_no 等)的归一化由工具层 _common.normalize_string_fields 处理。
    本函数只处理 apply 脚本层面的 YAML 标量:date → ISO 字符串、period int → str、
    单元素 dict 列表 → dict(用于 params 嵌套)。
    """
    out = {}
    for k, v in args.items():
        if hasattr(v, "isoformat"):  # date / datetime
            out[k] = v.isoformat()
        elif isinstance(v, bool):
            out[k] = v
        elif isinstance(v, int) and k in {"period", "year"}:
            out[k] = str(v)
        elif isinstance(v, dict):
            out[k] = _normalize_yaml_scalars(v)
        elif isinstance(v, list):
            if len(v) == 1 and isinstance(v[0], dict):
                out[k] = _normalize_yaml_scalars(v[0])
            elif all(isinstance(item, dict) for item in v) and len(v) >= 1:
                merged: dict = {}
                for item in v:
                    merged.update(_normalize_yaml_scalars(item))
                out[k] = merged
            else:
                out[k] = [
                    (item.isoformat() if hasattr(item, "isoformat") else item)
                    for item in v
                ]
        else:
            out[k] = v
    return out


def _build_tool_args(op: dict, refs: dict, source_template: dict) -> tuple[str, dict, list, list]:
    """把 op 转成 (tool_name, args, errors, warnings)。不做硬约束——硬约束在工具层。"""
    errors: list = []
    warnings: list = []
    op_type = op["op_type"]
    if op_type == "_invalid":
        return "", {}, [{"code": "invalid_heading", "detail": op.get("_raw", "")}], []

    if op_type not in OP_TYPE_MAP:
        return "", {}, [{"code": "unknown_op_type", "detail": f"op_type='{op_type}'"}], []

    tool_name, primary_field = OP_TYPE_MAP[op_type]
    fields = dict(op.get("fields") or {})

    # primary_arg 注入(标题第二段)
    primary_arg = op.get("primary_arg")
    if primary_field and primary_arg:
        fields[primary_field] = primary_arg
    elif op_type == "identity":
        fields["match_basis"] = primary_arg or "name_match"

    # fact 标题第三段作为 period
    if op_type == "fact" and op.get("title_third") and "period" not in fields:
        fields["period"] = op["title_third"]

    # ref 解析
    resolved, ref_errors = _resolve_refs(fields, refs)
    errors.extend(ref_errors)

    # YAML 标量归一化
    normalized = _normalize_yaml_scalars(resolved)

    # source_chain 注入(同时吸收 source_chain 笔误)
    final_args, sc_warnings = _inject_source_chain(normalized, source_template, tool_name)
    warnings.extend(sc_warnings)

    return tool_name, final_args, errors, warnings


def _execute_op(op: dict, refs: dict[str, str], source_template: dict, tools: dict) -> tuple[Any, list, list]:
    """执行单个 op,返回 (result, errors, warnings)。

    工具层会做硬约束(字段别名 / 白名单 / 字符串归一 / Pydantic / 词表)。
    本函数只透传工具层的 result(含 error/hint/warnings)。
    """
    tool_name, args, build_errors, build_warnings = _build_tool_args(op, refs, source_template)
    if build_errors:
        return None, build_errors, build_warnings
    if not tool_name:
        return None, [{"code": "no_tool", "detail": "tool name empty"}], build_warnings

    try:
        result = tools[tool_name](**args)
    except Exception as exc:
        # 工具层应该不抛 raw 异常(装饰器 catch 了),这里是终极兜底
        return None, [{"code": "tool_exception", "detail": f"{tool_name}: {exc}"}], []

    # 工具层返回 {error: ...} 时,透传到 errors
    if isinstance(result, dict) and "error" in result:
        err = {"code": result["error"], "detail": result.get("detail", "")}
        if result.get("hint"):
            err["hint"] = result["hint"]
        # 工具层可能也有 warnings(虽然失败时一般没有)
        tool_warnings = result.get("warnings") or []
        return None, [err], build_warnings + tool_warnings

    # 写入 refs
    result_ref = op.get("result_ref")
    if result_ref:
        id_field = {
            "node_create": "node_id",
            "edge_create": "edge_id",
            "fact_upsert": "fact_id",
            "event_create": "event_id",
            "gap_create": "gap_id",
            "uncertainty_create": "uncertainty_id",
            "identity_edge_create": "edge_id",
        }.get(tool_name)
        if id_field and isinstance(result, dict) and id_field in result:
            refs[result_ref] = result[id_field]

    # 合并 build 阶段 warnings(apply 软规整)+ 工具层 warnings(硬约束告警)
    tool_warnings = result.get("warnings") or [] if isinstance(result, dict) else []
    return result, [], build_warnings + tool_warnings


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def apply_md_file(md_path: Path, tools: dict, *, verbose: bool = True) -> dict:
    """应用单个 md 文件。"""
    text = md_path.read_text(encoding="utf-8")

    # v0.5.1:格式检测,early abort(问题 9)
    format_errors = detect_format_errors(text)
    if format_errors:
        if verbose:
            print(f"[format-abort] {md_path.name}: {'; '.join(format_errors)}", file=sys.stderr)
        return {
            "file": str(md_path),
            "error": "format_errors",
            "format_errors": format_errors,
            "hint": "请重新分派 integration-analyst,明确要求按 operations-md-template.md 输出三级标题格式",
        }

    parsed = parse_op_md(text)
    fm = parsed["frontmatter"]
    operations = parsed["operations"]

    if not fm:
        return {"file": str(md_path), "error": "no_frontmatter"}

    entity_id = fm.get("entity_id")
    source_template = {**DEFAULT_SOURCE_CHAIN_TEMPLATE, **(fm.get("source_chain_template") or {})}

    refs: dict[str, str] = {}
    if entity_id:
        refs["root"] = entity_id
        stock_code = fm.get("stock_code")
        if stock_code:
            refs[stock_code] = entity_id

    succeeded = 0
    failed_ops: list = []
    all_warnings: list = []

    for idx, op in enumerate(operations):
        result, errors, op_warnings = _execute_op(op, refs, source_template, tools)
        for w in op_warnings:
            all_warnings.append({"op_index": idx, "op": op.get("op_type"), "message": w})
        if errors:
            for e in errors:
                failed_ops.append({"op_index": idx, "op": op.get("op_type"), **e})
        else:
            succeeded += 1
        if verbose:
            tag = "ok" if not errors else "fail"
            ref_tag = f" → {op.get('result_ref')}" if op.get("result_ref") else ""
            err_tag = ""
            if errors:
                err_parts = [f":: {errors[0]['code']}"]
                if errors[0].get("hint"):
                    err_parts.append(f"hint: {errors[0]['hint']}")
                err_tag = " " + " | ".join(err_parts)
            warn_tag = f" (warn {len(op_warnings)})" if op_warnings else ""
            sys.stderr.write(
                f"  [{tag}] op#{idx} {op.get('op_type')}{ref_tag}{err_tag}{warn_tag}\n"
            )
            for w in op_warnings:
                sys.stderr.write(f"        warn: {w}\n")

    return {
        "file": str(md_path),
        "section": fm.get("section"),
        "stock_code": fm.get("stock_code"),
        "fiscal_year": fm.get("fiscal_year"),
        "total_ops": len(operations),
        "succeeded": succeeded,
        "failed": len(failed_ops),
        "errors": failed_ops,
        "warnings": all_warnings,
        "refs": refs,
    }


def apply_input(input_path: Path, tools: dict) -> list[dict]:
    if input_path.is_file():
        return [apply_md_file(input_path, tools)]
    if input_path.is_dir():
        results = []
        for mp in sorted(input_path.glob("*.md")):
            sys.stderr.write(f"\n=== {mp.name} ===\n")
            results.append(apply_md_file(mp, tools))
        return results
    raise FileNotFoundError(f"input 不存在: {input_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把 integration-analyst 输出的 op Markdown 批量应用到图谱"
    )
    parser.add_argument("--input", required=True, help="单 md 文件或目录")
    parser.add_argument(
        "--case-path",
        help="案件目录(含 case.db)。CLI 单独进程时用,主 agent 已开活跃案件时可省",
    )
    args = parser.parse_args(argv)

    if args.case_path:
        from investigation_graph.db import set_active_case
        case_db = Path(args.case_path) / "case.db"
        if not case_db.exists():
            sys.stderr.write(f"[error] case.db 不存在: {case_db}\n")
            return 1
        set_active_case(case_db)

    try:
        get_active_case()
    except NoActiveCaseError as exc:
        sys.stderr.write(f"[error] 无活跃案件: {exc}\n")
        return 1

    tools = _get_tool_fns()
    results = apply_input(Path(args.input), tools)

    summary = []
    for r in results:
        if "error" in r:
            sys.stderr.write(f"[fail] {r['file']}: {r['error']}\n")
            summary.append({"file": r["file"], "error": r["error"]})
            continue
        sys.stderr.write(
            f"[ok] {r['file']}: section={r['section']} "
            f"ops={r['total_ops']} succeeded={r['succeeded']} failed={r['failed']}\n"
        )
        summary.append({
            "file": r["file"],
            "section": r["section"],
            "succeeded": r["succeeded"],
            "failed": r["failed"],
            "warnings_count": len(r.get("warnings", [])),
            "errors": r["errors"],  # 完整不截断
            "warnings": r.get("warnings", [])[:10],
        })

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
