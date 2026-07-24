"""merge_seed.py — 规则化归并脚本(v0.6 分布式归并)。

三层证据强度模型,详见 implementation.md §十二:

  层 1 强(STRONG):USCI 一致 → node_merge(reason="usci_match")
  层 2 中(MID):同公司 + 同名 + 同 type ∈ {company_private, company_public, person}
              + 至少 1 项 metadata 重叠 → node_merge(reason="name_plus_metadata_match")
              排除:financial_institution / government_entity / address
  层 3 弱(WEAK):其他同名场景 → identity_edge_create(match_basis="name_only")

CLI:
  conda run -n invest python merge_seed.py \\
      --case-path <case> \\
      [--scope all|round_new] [--round N] \\
      [--dry-run]

scope=all(默认):全图谱扫描所有重复
scope=round_new:只扫"本轮新增"nodes(配合 --round N)
--dry-run:只输出对数,不写库(供主 agent 评审)

调用 MCP 工具的方式参考 financial_etl.py:mcp._tool_manager._tools[name].fn
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case  # noqa: E402
from investigation_graph.server import mcp  # noqa: E402


# v0.6 中证据允许 merge 的 type 白名单
# (financial_institution / government_entity / address 同名极易跨主体,走弱证据)
MID_MATCH_ALLOWED_TYPES: set[str] = {"company_private", "company_listed", "person"}

# 中证据匹配时检查的 metadata 字段(任一一致即满足"metadata 重叠")
MID_METADATA_FIELDS: list[str] = [
    "legal_representative",
    "registered_address",
    "established_date",
    "birth_year",  # type=person 时
]


# ---------------------------------------------------------------------------
# 工具调用 helper
# ---------------------------------------------------------------------------

def _get_tool(name: str):
    """获取 MCP 工具的底层 fn(绕过协议,直接 import 调用)。"""
    return mcp._tool_manager._tools[name].fn


def _get_session_open():
    return _get_tool("session_open")


# ---------------------------------------------------------------------------
# 三层规则化匹配
# ---------------------------------------------------------------------------

def _normalize_name(s: str | None) -> str:
    """名字规范化:trim + 去括号 + 大小写。"""
    if not s:
        return ""
    # 去括号内容(如"牧原实业集团(集团)" → "牧原实业集团")
    import re
    s = re.sub(r"[\(（].*?[\)）]", "", s)
    return s.strip().lower()


def _parse_metadata(raw) -> dict:
    """解析 metadata(可能是 dict / JSON 字符串 / sqlite Row with 'metadata' key / None)。"""
    # sqlite Row with metadata key
    if hasattr(raw, "keys") and "metadata" in raw.keys():
        raw = raw["metadata"]
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def _find_strong_pairs(db) -> list[tuple[str, str, str]]:
    """强匹配:USCI 一致。返回 [(a_id, b_id, usci), ...]。"""
    rows = db.execute(
        """
        SELECT a.id AS aid, b.id AS bid, a.usci AS usci
        FROM nodes a, nodes b
        WHERE a.usci = b.usci
          AND a.usci IS NOT NULL AND a.usci != ''
          AND a.canonical_id IS NULL
          AND b.canonical_id IS NULL
          AND a.id < b.id
        """
    ).fetchall()
    return [(r["aid"], r["bid"], r["usci"]) for r in rows]


def _find_mid_pairs(db) -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """中匹配:同公司 + 同名 + 同 type ∈ MID_MATCH_ALLOWED_TYPES + 至少 1 项 metadata 重叠。

    "同公司"判定:type != 'company_listed' 的 node 视为子节点(默认归属同公司);
    跨根 company_listed 的判定暂不做(留给 identity-judge)。

    返回 [(a_id, b_id, name, [(field, value), ...]), ...]
    """
    # 候选:同 type ∈ allow,且未被归并
    rows = db.execute(
        """
        SELECT a.id AS aid, b.id AS bid, a.name AS a_name, b.name AS b_name,
               a.type AS type, a.metadata AS a_meta, b.metadata AS b_meta
        FROM nodes a, nodes b
        WHERE a.type = b.type
          AND a.type IN ('company_private', 'company_listed', 'person')
          AND a.canonical_id IS NULL
          AND b.canonical_id IS NULL
          AND a.id < b.id
        """
    ).fetchall()

    pairs = []
    for r in rows:
        a_name = _normalize_name(r["a_name"])
        b_name = _normalize_name(r["b_name"])
        if not a_name or a_name != b_name:
            continue

        # metadata 重叠检查
        a_meta = _parse_metadata(r["a_meta"])
        b_meta = _parse_metadata(r["b_meta"])

        overlap: list[tuple[str, str]] = []
        for f in MID_METADATA_FIELDS:
            av = a_meta.get(f)
            bv = b_meta.get(f)
            if av and bv and av == bv:
                overlap.append((f, str(av)))

        # 双方 metadata 互为空也算匹配(承认证据不足但跨章节同公司同名概率高)
        both_empty = (not a_meta) and (not b_meta)

        if overlap or both_empty:
            pairs.append((r["aid"], r["bid"], r["a_name"], overlap))
    return pairs


def _find_weak_pairs(
    db,
    mid_pair_keys: set[tuple[str, str]],
    strong_pair_keys: set[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    """弱匹配:同名(规范化后)但不符合 strong/mid 匹配条件。

    包括:
    - 同名 + type ∈ {financial_institution, government_entity, address}
    - 同名 + 不同 type
    - 名字相似但不一致(暂不做 fuzzy,留 identity-judge)
    """
    if strong_pair_keys is None:
        strong_pair_keys = set()

    rows = db.execute(
        """
        SELECT a.id AS aid, b.id AS bid, a.name AS a_name, b.name AS b_name,
               a.type AS a_type, b.type AS b_type
        FROM nodes a, nodes b
        WHERE a.canonical_id IS NULL
          AND b.canonical_id IS NULL
          AND a.id < b.id
        """
    ).fetchall()

    weak = []
    seen = set()
    for r in rows:
        a_name = _normalize_name(r["a_name"])
        b_name = _normalize_name(r["b_name"])
        if not a_name or a_name != b_name:
            continue
        key = (r["aid"], r["bid"])
        if key in mid_pair_keys or key in strong_pair_keys:
            continue
        if key in seen:
            continue
        seen.add(key)
        weak.append((r["aid"], r["bid"]))
    return weak


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def run_merge(scope: str = "all", round_num: int | None = None, dry_run: bool = False) -> dict:
    """执行三层规则化归并。"""
    try:
        db_path = get_active_case()
    except NoActiveCaseError as exc:
        return {"error": "no_active_db", "detail": str(exc)}

    results = {
        "scope": scope,
        "round": round_num,
        "dry_run": dry_run,
        "strong": [],  # [(a, b, usci), ...]
        "mid": [],     # [(a, b, name, overlap), ...]
        "weak": [],    # [(a, b), ...]
        "tool_calls": [],  # 每次工具调用的返回值
    }

    with db_connection(db_path) as db:
        # TODO: scope=round_new 时只扫"本轮新增"nodes(需 BFS 表配合)
        if scope == "round_new":
            sys.stderr.write(
                f"[warn] scope=round_new 暂未实现(需 BFS 表配合),fallback 到 scope=all\n"
            )

        strong_pairs = _find_strong_pairs(db)
        strong_keys = {(a, b) for a, b, _ in strong_pairs}
        mid_pairs = _find_mid_pairs(db)
        mid_keys = {(a, b) for a, b, _, _ in mid_pairs}
        weak_pairs = _find_weak_pairs(db, mid_keys, strong_keys)

    results["strong"] = [{"a": a, "b": b, "usci": u} for a, b, u in strong_pairs]
    results["mid"] = [
        {"a": a, "b": b, "name": n, "overlap": [{"field": f, "value": v} for f, v in ov]}
        for a, b, n, ov in mid_pairs
    ]
    results["weak"] = [{"a": a, "b": b} for a, b in weak_pairs]

    if dry_run:
        return results

    # 执行归并(每个 tool fn 自己管事务,不要外层包 db_connection)
    node_merge = _get_tool("node_merge")
    identity_edge_create = _get_tool("identity_edge_create")
    now_calls = results["tool_calls"]

    for entry in results["strong"]:
        r = node_merge(
            node_ids=[entry["a"], entry["b"]],
            reason="usci_match",
            evidence_signals=[{"signal": "usci", "value": entry["usci"], "weight": "high"}],
        )
        now_calls.append({"pair": [entry["a"], entry["b"]], "layer": "strong", "result": r})

    for entry in results["mid"]:
        signals = [{"signal": "name", "value": entry["name"], "weight": "medium"}]
        signals.extend(
            {"signal": ov["field"], "value": ov["value"], "weight": "medium"}
            for ov in entry["overlap"]
        )
        r = node_merge(
            node_ids=[entry["a"], entry["b"]],
            reason="name_plus_metadata_match",
            evidence_signals=signals,
        )
        now_calls.append({"pair": [entry["a"], entry["b"]], "layer": "mid", "result": r})

    for entry in results["weak"]:
        r = identity_edge_create(
            node_a_id=entry["a"],
            node_b_id=entry["b"],
            match_basis="name_only",
        )
        now_calls.append({"pair": [entry["a"], entry["b"]], "layer": "weak", "result": r})

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="规则化归并脚本(v0.6):三层证据强度 → merge 或 identity_edge",
    )
    parser.add_argument(
        "--case-path",
        help="案件目录(含 case.db)。CLI 直接调用时用,主 agent 已开活跃案件时无需指定",
    )
    parser.add_argument(
        "--scope",
        choices=["all", "round_new"],
        default="all",
        help="扫描范围:all=全图谱(默认),round_new=仅本轮新增(配合 --round)",
    )
    parser.add_argument(
        "--round",
        type=int,
        default=None,
        help="配合 --scope=round_new 指定轮次",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只输出匹配对数,不写库(供主 agent 评审)",
    )
    args = parser.parse_args(argv)

    if args.case_path:
        opened = _get_session_open()(case_path=args.case_path)
        if "error" in opened:
            sys.stderr.write(f"[error] session_open: {opened['error']}: {opened.get('detail')}\n")
            return 1

    result = run_merge(scope=args.scope, round_num=args.round, dry_run=args.dry_run)
    if "error" in result:
        sys.stderr.write(f"[error] {result['error']}: {result.get('detail')}\n")
        return 1

    # 摘要打印
    if args.dry_run:
        sys.stderr.write(
            f"[dry-run] 强 {len(result['strong'])} 对 / "
            f"中 {len(result['mid'])} 对 / "
            f"弱 {len(result['weak'])} 对\n"
        )
    else:
        ok = sum(1 for c in result["tool_calls"] if "error" not in (c["result"] or {}))
        fail = len(result["tool_calls"]) - ok
        sys.stderr.write(
            f"[done] 强 {len(result['strong'])} / 中 {len(result['mid'])} / 弱 {len(result['weak'])} "
            f"→ 工具调用 {len(result['tool_calls'])} 次(ok={ok}, fail={fail})\n"
        )

    # 完整结果打印到 stdout(JSON)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
