"""tools/_common.py — MCP 工具层共享硬约束集中化(v0.5)。

设计原则(详见 data-model.md §一原则 4):
- 所有数据库交互必经 MCP 工具层
- 工具层是图谱合法性的唯一约束层
- 任何调用方(skill 脚本 / MCP 客户端 / 未来扩展)都自动享受同一套硬约束

本模块封装的工具:

1. **apply_field_aliases**:把 agent 常见笔误字段名自动转换
   (如 `source_chain` → `source_chain_entry`),不抛错

2. **filter_unknown_fields**:基于 Pydantic Input 类的字段集合剥离未知字段
   (避免 fn(**args) 抛 raw TypeError),剥离 + warning

3. **normalize_string_fields / normalize_nested_strings**:把"语义上是字符串"
   但被 YAML 解析成 int 的字段(如 usci 91411300XXX)强制转 str

4. **wrap_tool_call**:工具层统一调度入口
   - 应用别名 / 白名单 / 字符串归一化
   - catch raw TypeError / KeyError / sqlite 异常,返回结构化 {error, detail, hint}
   - 把 warnings 注入到成功返回的 dict 里

wrap_tool_call 不改变成功路径的返回结构,只增强失败路径。
保留每个 tool 的显式 Pydantic 校验,wrap_tool_call 是兜底。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from investigation_graph.db import NoActiveCaseError

# ---------------------------------------------------------------------------
# 字段别名表(LLM 常见笔误 → 工具层正确字段名)
# ---------------------------------------------------------------------------

FIELD_ALIASES: dict[str, str] = {
    "source_chain": "source_chain_entry",  # 漏写 _entry
    "source": "source_chain_entry",
    "sc": "source_chain_entry",
    "disclosed_at_field": "disclosed_at",
    "valid_from_field": "valid_from",
}

# ---------------------------------------------------------------------------
# 强制字符串字段(按工具分组)
# ---------------------------------------------------------------------------

# 这些字段语义上是字符串,但 YAML/JSON 解析时可能被识别为 int(数字开头)。
# 在 Pydantic 校验前显式转 str,避免 invalid_input 错误。
STRING_FIELDS_BY_TOOL: dict[str, set[str]] = {
    "node_create": {"usci"},
    "edge_create": {"valid_from", "valid_to"},
    "event_create": {"at", "disclosed_at"},
    "identity_edge_create": {"match_basis"},
    # gap / uncertainty 没有"数字开头字符串"字段
}

# 嵌套字段(params / metadata)里语义上是字符串但常被解析为 int 的子字段
# (如 params.case_no, params.stock_code)
NESTED_STRING_KEYS: set[str] = {
    "case_no",
    "stock_code",
    "auditor_firm",
    "signed_cpa",
}


# ---------------------------------------------------------------------------
# 字段别名转换
# ---------------------------------------------------------------------------


def apply_field_aliases(args: dict) -> tuple[dict, list[str]]:
    """把笔误字段名转换成正确字段名,返回 (新 args, 转换日志列表)。"""
    out: dict = {}
    converted: list[str] = []
    for k, v in args.items():
        if k in FIELD_ALIASES:
            new_k = FIELD_ALIASES[k]
            if new_k in out:
                converted.append(f"重复字段 {k} → {new_k}(已有值,后者覆盖)")
            else:
                converted.append(f"{k} → {new_k}")
            out[new_k] = v
        else:
            out[k] = v
    return out, converted


# ---------------------------------------------------------------------------
# 字段白名单过滤
# ---------------------------------------------------------------------------


def filter_unknown_fields(
    tool_name: str, input_cls: type[BaseModel] | None, args: dict
) -> tuple[dict, list[str]]:
    """基于 Pydantic Input 类的 model_fields 剥离未知字段。

    工具层 fn(**args) 不接受任何非法 kwarg,直接抛 TypeError。本函数在调用前
    把工具不认识的字段剥离,避免原始 Python 异常,并把剥离的字段记 warning。
    """
    if input_cls is None:
        return args, []
    valid_fields = set(input_cls.model_fields.keys())
    kept: dict = {}
    dropped: list[str] = []
    for k, v in args.items():
        if k in valid_fields:
            kept[k] = v
        else:
            dropped.append(k)
    return kept, dropped


# ---------------------------------------------------------------------------
# 强制字符串字段归一化
# ---------------------------------------------------------------------------


def _coerce_str(v: Any) -> Any:
    """把 int / float / date / datetime 转成 str(保留 bool / None / str / 其他类型)。"""
    if v is None or isinstance(v, bool) or isinstance(v, str):
        return v
    if hasattr(v, "isoformat"):  # date / datetime
        return v.isoformat()
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return v


def normalize_string_fields(tool_name: str, args: dict) -> dict:
    """对 STRING_FIELDS_BY_TOOL 内的顶层字段强制 str。"""
    out = dict(args)
    for field in STRING_FIELDS_BY_TOOL.get(tool_name, set()):
        if field in out:
            out[field] = _coerce_str(out[field])
    return out


def normalize_nested_strings(args: dict) -> dict:
    """递归处理嵌套字段(params / metadata)里的字符串字段。

    对 params / metadata 内的 dict,若 key 在 NESTED_STRING_KEYS 内,
    把 value 强制 str。也递归处理 params.items 内的 dict 列表。
    """
    out = dict(args)
    for outer_key in ("params", "metadata"):
        if outer_key not in out or not isinstance(out[outer_key], dict):
            continue
        out[outer_key] = _normalize_dict_recursive(out[outer_key])
    return out


def _normalize_dict_recursive(d: dict) -> dict:
    """递归扫描 dict,把 NESTED_STRING_KEYS 内的 key 强制 str。"""
    out: dict = {}
    for k, v in d.items():
        if k in NESTED_STRING_KEYS:
            out[k] = _coerce_str(v)
        elif isinstance(v, dict):
            out[k] = _normalize_dict_recursive(v)
        elif isinstance(v, list):
            out[k] = [
                _normalize_dict_recursive(item) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# 错误 hint 表
# ---------------------------------------------------------------------------

# 基于错误码 / 字段名的修复建议
HINT_BY_ERROR_CODE: dict[str, str] = {
    "invalid_metric": "metric 不在三层词表(core/extensions/custom)内;若是派生量应不写",
    "invalid_type": "type 不在 entity-types / relation-types 词表",
    "invalid_reference": "引用的 node_id 不存在(可能 ref 未声明或拼写错)",
    "unresolved_ref": "ref 字段引用了未声明的 result_ref",
    "invalid_input": "Pydantic 类型校验失败,检查字段值类型",
}

# 基于缺失字段名的修复建议(从 ValidationError / TypeError 提取)
HINT_BY_MISSING_FIELD: dict[str, str] = {
    "type": "检查 op 标题第二段是否漏写 type/metric/reason/kind",
    "metric": "检查 fact op 标题第二段是否漏写 metric 名",
    "period": "fact op 需要 period 字段(可写在标题第三段或字段列表)",
    "name": "node op 顶层必须有 name 字段(不要只写 metadata.xxx)",
    "at": "event op 需要 at 字段(ISO 日期)",
    "expected_field": "gap op 需要 expected_field 字段",
    "reason": "gap op 标题第二段需要 gap-reason 值",
    "kind": "uncertainty op 标题第二段需要 kind 值",
    "node_a_id": "identity op 需要 node_a 字段",
    "node_b_id": "identity op 需要 node_b 字段",
    "source_id": "edge op 需要 source_id / from 字段",
    "target_id": "edge op 需要 target_id / to 字段",
    "entity_id": "需要 entity_id / entity 字段",
}


def _hint_for_exception(exc: Exception, tool_name: str) -> str:
    """根据异常类型推测修复建议。"""
    msg = str(exc)

    # Pydantic ValidationError
    if isinstance(exc, ValidationError):
        # 提取缺失字段名
        for err in exc.errors():
            loc = err.get("loc", ())
            if loc:
                field = loc[-1]
                if field in HINT_BY_MISSING_FIELD:
                    return HINT_BY_MISSING_FIELD[field]
        return "Pydantic 校验失败,检查字段值类型"

    # TypeError: missing required positional argument
    if "missing" in msg and "required" in msg:
        import re
        m = re.search(r"'(\w+)'", msg)
        if m:
            return HINT_BY_MISSING_FIELD.get(m.group(1), f"必填字段 '{m.group(1)}' 缺失")

    # TypeError: unexpected keyword argument
    if "unexpected keyword argument" in msg:
        import re
        m = re.search(r"'(\w+)'", msg)
        if m:
            return f"字段 '{m.group(1)}' 不被 {tool_name} 接受"

    # sqlite3 异常
    if isinstance(exc, sqlite3.IntegrityError):
        return "数据库完整性约束失败(如外键 / CHECK / UNIQUE)"
    if isinstance(exc, sqlite3.OperationalError):
        return "数据库操作错误(如锁等待 / 类型不匹配)"

    return ""


def _hint_for_failed_result(error_code: str, detail: str, tool_name: str) -> str:
    """对 fn 体已 return {error, ...} 的情况,基于 error_code + detail 推断 hint。"""
    # 优先用 error code 表
    if error_code in HINT_BY_ERROR_CODE:
        # invalid_input 时尝试从 detail 提取字段名
        if error_code == "invalid_input":
            for field, hint in HINT_BY_MISSING_FIELD.items():
                if field in detail:
                    return hint
            # detail 里 "missing required argument 'xxx'"
            import re
            m = re.search(r"'(\w+)'", detail)
            if m:
                return HINT_BY_MISSING_FIELD.get(m.group(1), f"必填字段 '{m.group(1)}' 缺失")
        return HINT_BY_ERROR_CODE[error_code]

    # 无明确 error code,fallback 到 detail 提取
    for field, hint in HINT_BY_MISSING_FIELD.items():
        if field in detail:
            return hint
    return ""


# ---------------------------------------------------------------------------
# wrap_tool_call:统一调度入口
# ---------------------------------------------------------------------------


def wrap_tool_call(
    fn: Callable,
    input_cls: type[BaseModel] | None,
    tool_name: str,
    **kwargs,
) -> dict:
    """工具层统一调度入口。

    在调用 fn 前应用三道预处理:
    1. apply_field_aliases(笔误兜底)
    2. filter_unknown_fields(白名单剥离)
    3. normalize_string_fields + normalize_nested_strings(强制 str)

    调用 fn 时 catch 所有异常,转结构化返回:
    - NoActiveCaseError → {"error": "no_active_db", ...}
    - ValidationError → {"error": "invalid_input", "detail": 逐字段错误, "hint": ...}
    - TypeError / KeyError / sqlite 异常 → {"error": "internal_error" or 具体, "hint": ...}
    - 其他 Exception → {"error": "internal_error", ...}

    成功返回时:
    - 把字段转换 / 剥离日志作为 warnings 字段加到 result dict 里(若 result 是 dict)
    """
    # 三道预处理
    args, alias_logs = apply_field_aliases(kwargs)
    args, dropped = filter_unknown_fields(tool_name, input_cls, args)
    args = normalize_string_fields(tool_name, args)
    args = normalize_nested_strings(args)

    warnings: list[str] = []
    for log in alias_logs:
        warnings.append(f"字段别名转换: {log}")
    for d in dropped:
        warnings.append(f"剥离未知字段: {d}(工具 {tool_name} 不接受)")

    # 调用 fn
    try:
        result = fn(**args)
    except NoActiveCaseError as exc:
        return {"error": "no_active_db", "detail": str(exc)}
    except ValidationError as exc:
        # 把 ValidationError 的逐字段错误拼成 detail
        err_lines: list[str] = []
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ()))
            msg = err.get("msg", "")
            err_lines.append(f"{loc}: {msg}")
        detail = "; ".join(err_lines) if err_lines else str(exc)
        hint = _hint_for_exception(exc, tool_name)
        out = {"error": "invalid_input", "detail": detail}
        if hint:
            out["hint"] = hint
        return out
    except (TypeError, KeyError, sqlite3.Error) as exc:
        hint = _hint_for_exception(exc, tool_name)
        # TypeError 里 "missing" 或 "unexpected" 给个语义化错误码
        msg = str(exc)
        if "missing" in msg and "required" in msg:
            code = "invalid_input"
        elif "unexpected keyword argument" in msg:
            code = "invalid_input"
        else:
            code = "internal_error"
        out = {"error": code, "detail": f"{tool_name}: {msg}"}
        if hint:
            out["hint"] = hint
        return out
    except Exception as exc:  # noqa: BLE001
        hint = _hint_for_exception(exc, tool_name)
        out = {"error": "internal_error", "detail": f"{tool_name}: {exc}"}
        if hint:
            out["hint"] = hint
        return out

    # 成功路径:把 warnings 加到 result(若 result 是 dict)
    if warnings and isinstance(result, dict) and "error" not in result:
        existing_warnings = result.get("warnings") or []
        result["warnings"] = existing_warnings + warnings
    return result


# ---------------------------------------------------------------------------
# 装饰器:不改 tool 函数体,只增强预处理 + 兜底异常
# ---------------------------------------------------------------------------


def with_hard_constraints(input_cls: type[BaseModel] | None, tool_name: str):
    """装饰器:在 @mcp.tool 之前应用。

    装饰后的函数会:
    1. 对入参做字段别名 / 白名单 / 字符串归一化(预处理)
    2. 调用原函数
    3. 把字段转换 / 剥离日志作为 warnings 加到返回 dict
    4. 兜底 catch 原 fn 抛出的 raw 异常,返回结构化 {error, detail, hint}

    装饰器不改原函数体,只在外层包装。原函数内的 try: InputClass() except
    显式校验仍然生效,提供精确错误码;装饰器只兜底漏出的异常。
    """

    def decorator(fn: Callable) -> Callable:
        def wrapper(**kwargs):
            # 三道预处理
            args, alias_logs = apply_field_aliases(kwargs)
            args, dropped = filter_unknown_fields(tool_name, input_cls, args)
            args = normalize_string_fields(tool_name, args)
            args = normalize_nested_strings(args)

            warnings: list[str] = []
            for log in alias_logs:
                warnings.append(f"字段别名转换: {log}")
            for d in dropped:
                warnings.append(f"剥离未知字段: {d}(工具 {tool_name} 不接受)")

            # 调用原 fn(catch 漏出的 raw 异常)
            try:
                result = fn(**args)
            except NoActiveCaseError as exc:
                return {"error": "no_active_db", "detail": str(exc)}
            except ValidationError as exc:
                err_lines: list[str] = []
                for err in exc.errors():
                    loc = ".".join(str(x) for x in err.get("loc", ()))
                    msg = err.get("msg", "")
                    err_lines.append(f"{loc}: {msg}")
                detail = "; ".join(err_lines) if err_lines else str(exc)
                hint = _hint_for_exception(exc, tool_name)
                out = {"error": "invalid_input", "detail": detail}
                if hint:
                    out["hint"] = hint
                return out
            except (TypeError, KeyError, sqlite3.Error) as exc:
                hint = _hint_for_exception(exc, tool_name)
                msg = str(exc)
                if "missing" in msg and "required" in msg:
                    code = "invalid_input"
                elif "unexpected keyword argument" in msg:
                    code = "invalid_input"
                else:
                    code = "internal_error"
                out = {"error": code, "detail": f"{tool_name}: {msg}"}
                if hint:
                    out["hint"] = hint
                return out
            except Exception as exc:  # noqa: BLE001
                hint = _hint_for_exception(exc, tool_name)
                out = {"error": "internal_error", "detail": f"{tool_name}: {exc}"}
                if hint:
                    out["hint"] = hint
                return out

            # 成功路径:把 warnings 加到 result
            if isinstance(result, dict) and "error" not in result:
                if warnings:
                    existing = result.get("warnings") or []
                    result["warnings"] = existing + warnings
            elif isinstance(result, dict) and "error" in result:
                # 失败路径:fn 体已 return {error, ...}。基于 error code + detail
                # 推断 hint,补充到 result(原 fn 体的 invalid_input 通常没 hint)
                err_code = result.get("error", "")
                detail = result.get("detail", "")
                hint = result.get("hint") or _hint_for_failed_result(err_code, detail, tool_name)
                if hint:
                    result["hint"] = hint
            elif isinstance(result, list) and warnings:
                # 列表返回(如 node_search)无法直接挂 warnings,跳过
                pass
            return result

        # FastMCP 通过签名发现参数;wrapper 签名是 (**kwargs),会丢失签名。
        # 解决:用 functools.wraps 保留原签名。
        import functools
        wrapped = functools.wraps(fn)(wrapper)
        return wrapped

    return decorator
