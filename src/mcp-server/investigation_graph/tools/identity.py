"""消歧工具：identity_edge_create, identity_edge_update, node_merge, node_unmerge。"""

from __future__ import annotations

import json
import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    IdentityEdgeCreateInput,
    IdentityEdgeUpdateInput,
    NodeMergeInput,
    NodeUnmergeInput,
)
from investigation_graph.queries import build_update
from investigation_graph.tools._common import with_hard_constraints
from investigation_graph.tools.nodes import _edge_row_to_dict, _insert_source_chain, _node_row_to_dict


def _get_edge(db, edge_id: str) -> dict | None:
    row = db.execute("SELECT * FROM edges WHERE id = ?", (edge_id,)).fetchone()
    if row is None:
        return None
    return _edge_row_to_dict(row)


def _get_node(db, node_id: str) -> dict | None:
    row = db.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
    if row is None:
        return None
    return _node_row_to_dict(row)


def register_identity_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    @with_hard_constraints(IdentityEdgeCreateInput, "identity_edge_create")
    def identity_edge_create(
        node_a_id: str,
        node_b_id: str,
        match_basis: str = "name_match",
    ) -> dict:
        """创建 type='identity' 的边，表示两个节点可能为同一实体。

        identity 边的 params 携带 match_basis（不再使用 intensity）。
        """
        try:
            IdentityEdgeCreateInput(node_a_id=node_a_id, node_b_id=node_b_id, match_basis=match_basis)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            if not _get_node(db, node_a_id):
                return {"error": "not_found", "detail": f"node {node_a_id} not found"}
            if not _get_node(db, node_b_id):
                return {"error": "not_found", "detail": f"node {node_b_id} not found"}

            source_id, target_id = (node_a_id, node_b_id) if node_a_id <= node_b_id else (node_b_id, node_a_id)

            existing = db.execute(
                "SELECT id FROM edges WHERE source_id=? AND target_id=? AND type='identity'",
                (source_id, target_id),
            ).fetchone()
            if existing:
                return {"edge_id": existing["id"], "created": False}

            edge_id = str(uuid.uuid4())
            now = now_iso()
            params_json = json.dumps({"match_basis": match_basis})
            db.execute(
                """INSERT INTO edges
                   (id, source_id, target_id, type, direction, body, params,
                    verification_status, confidence, first_seen, last_updated)
                   VALUES (?, ?, ?, 'identity', 'undirected', ?, ?, 'unverified', 'medium', ?, ?)""",
                (edge_id, source_id, target_id, f"match_basis: {match_basis}", params_json, now, now),
            )

            return {"edge_id": edge_id, "created": True}

    @mcp.tool()
    @with_hard_constraints(IdentityEdgeUpdateInput, "identity_edge_update")
    def identity_edge_update(
        identity_edge_id: str,
        evidence_entry: dict | None = None,
        verification_status: str | None = None,
    ) -> dict:
        """更新 identity 边；若提供 evidence_entry，写入 identity_evidence 表。"""
        try:
            IdentityEdgeUpdateInput(
                identity_edge_id=identity_edge_id,
                evidence_entry=evidence_entry,
                verification_status=verification_status,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            edge = _get_edge(db, identity_edge_id)
            if edge is None:
                return {"error": "not_found", "detail": f"identity edge {identity_edge_id} not found"}
            if edge["type"] != "identity":
                return {"error": "invalid_type", "detail": "edge is not an identity edge"}

            fields: dict[str, object] = {}
            if verification_status is not None:
                fields["verification_status"] = verification_status

            if fields:
                sql, params = build_update("edges", fields, "id", identity_edge_id)
                db.execute(sql, params)

            if evidence_entry:
                ev_id = str(uuid.uuid4())
                db.execute(
                    """INSERT INTO identity_evidence
                       (id, identity_edge_id, signal_name, signal_value, direction, weight,
                        source_entry_id, recorded_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        ev_id,
                        identity_edge_id,
                        evidence_entry.get("signal_name", ""),
                        evidence_entry.get("signal_value"),
                        evidence_entry.get("direction", "neutral"),
                        evidence_entry.get("weight", "medium"),
                        evidence_entry.get("source_entry_id"),
                        now_iso(),
                    ),
                )

            return _get_edge(db, identity_edge_id)

    @mcp.tool()
    @with_hard_constraints(NodeMergeInput, "node_merge")
    def node_merge(
        node_ids: list[str],
        reason: str = "",
        evidence_signals: list[dict] | None = None,
        identity_edge_id: str | None = None,
    ) -> dict:
        """合并多个节点为一个。保留第一个 node_id 作为主节点，迁移关系和属性。

        归并机制(v0.6 起增强,详见 implementation.md §十二):
        - 被吸收节点的 canonical_id 设置为主节点(软归并保留原行,便于追溯)
        - 边的 source_id/target_id 直接迁移到主节点(硬归并)
        - body 简单拼接,主节点在前
        - reason 必须用规则化枚举值("" / usci_match / name_plus_metadata_match /
          identity_judge_confirmed)
        - 若传 evidence_signals 或 identity_edge_id,会:
          * 自动创建 identity_edge(若未提供 identity_edge_id)
          * 写 identity_evidence 多条(证据快照)
          * merge_history.evidence_snapshot 记录证据 JSON
          * merge_history.identity_edge_id 关联

        向后兼容:旧调用(reason="", 无 evidence_signals/identity_edge_id)仍工作,
        evidence_snapshot 写 "{}"。
        """
        try:
            NodeMergeInput(
                node_ids=node_ids,
                reason=reason,
                evidence_signals=evidence_signals,
                identity_edge_id=identity_edge_id,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        # v0.6:reason 枚举校验(向后兼容,允许 "")
        VALID_REASONS = {
            "",
            "usci_match",
            "name_plus_metadata_match",
            "identity_judge_confirmed",
        }
        if reason not in VALID_REASONS:
            return {
                "error": "invalid_input",
                "detail": f"reason '{reason}' not in valid set: {sorted(VALID_REASONS)}",
                "hint": "归并 reason 必须用规则化枚举值(usci_match / name_plus_metadata_match / identity_judge_confirmed)",
            }

        with db_connection(db_path) as db:
            nodes = []
            for nid in node_ids:
                node = _get_node(db, nid)
                if node is None:
                    return {"error": "not_found", "detail": f"node {nid} not found"}
                nodes.append(node)

            merged_node_id = node_ids[0]
            absorbed_ids = node_ids[1:]
            now = now_iso()

            # v0.6:证据留痕
            # 1) 若提供了 identity_edge_id,从 identity_evidence 表 SELECT 该 edge 的所有证据
            # 2) 若提供了 evidence_signals(且无 identity_edge_id),自动创建 identity_edge + 写 evidence
            # 3) 都没有 → evidence_snapshot = "{}"(向后兼容)
            effective_edge_id = identity_edge_id
            evidence_snapshot_dict: dict = {}

            if identity_edge_id:
                # 验证 edge 存在且为 identity 类型
                edge = _get_edge(db, identity_edge_id)
                if edge is None:
                    return {"error": "not_found", "detail": f"identity_edge {identity_edge_id} not found"}
                if edge["type"] != "identity":
                    return {"error": "invalid_type", "detail": f"edge {identity_edge_id} is not identity type"}
                # 拉取该 edge 的所有证据
                ev_rows = db.execute(
                    "SELECT signal_name, signal_value, direction, weight FROM identity_evidence WHERE identity_edge_id = ?",
                    (identity_edge_id,),
                ).fetchall()
                evidence_snapshot_dict = {
                    "identity_edge_id": identity_edge_id,
                    "signals_from_evidence_table": [
                        {
                            "signal": r["signal_name"],
                            "value": r["signal_value"],
                            "direction": r["direction"],
                            "weight": r["weight"],
                        }
                        for r in ev_rows
                    ],
                }
            elif evidence_signals:
                # 自动建 identity_edge 连接主节点与第一个 absorbed
                first_absorbed = absorbed_ids[0]
                source_id, target_id = (
                    (merged_node_id, first_absorbed)
                    if merged_node_id <= first_absorbed
                    else (first_absorbed, merged_node_id)
                )
                existing_edge = db.execute(
                    "SELECT id FROM edges WHERE source_id=? AND target_id=? AND type='identity'",
                    (source_id, target_id),
                ).fetchone()
                if existing_edge:
                    effective_edge_id = existing_edge["id"]
                else:
                    effective_edge_id = str(uuid.uuid4())
                    db.execute(
                        """INSERT INTO edges
                           (id, source_id, target_id, type, direction, body, params,
                            verification_status, confidence, first_seen, last_updated)
                           VALUES (?, ?, ?, 'identity', 'undirected', ?, ?, 'verified', 'high', ?, ?)""",
                        (
                            effective_edge_id,
                            source_id,
                            target_id,
                            f"match_basis: {reason}",
                            json.dumps({"match_basis": reason, "auto_created_at_merge": True}),
                            now,
                            now,
                        ),
                    )
                # 为每条 signal 写一条 identity_evidence
                for sig in evidence_signals:
                    ev_id = str(uuid.uuid4())
                    db.execute(
                        """INSERT INTO identity_evidence
                           (id, identity_edge_id, signal_name, signal_value, direction, weight,
                            source_entry_id, recorded_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            ev_id,
                            effective_edge_id,
                            sig.get("signal", ""),
                            sig.get("value"),
                            sig.get("direction", "supporting"),
                            sig.get("weight", "medium"),
                            sig.get("source_entry_id"),
                            now,
                        ),
                    )
                evidence_snapshot_dict = {
                    "identity_edge_id": effective_edge_id,
                    "signals": evidence_signals,
                    "reason": reason,
                }

            merged_body = "\n\n---\n\n".join(
                [f"# {n['name']} ({n['type']})\n{n['body']}" for n in nodes]
            )
            db.execute(
                "UPDATE nodes SET body = ?, last_updated = ? WHERE id = ?",
                (merged_body, now, merged_node_id),
            )

            for absorbed in absorbed_ids:
                db.execute(
                    "UPDATE edges SET source_id = ?, last_updated = ? WHERE source_id = ?",
                    (merged_node_id, now, absorbed),
                )
                db.execute(
                    "UPDATE edges SET target_id = ?, last_updated = ? WHERE target_id = ?",
                    (merged_node_id, now, absorbed),
                )

            for absorbed in absorbed_ids:
                db.execute(
                    "UPDATE nodes SET canonical_id = ?, last_updated = ? WHERE id = ?",
                    (merged_node_id, now, absorbed),
                )

            history_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO merge_history
                   (id, merged_node_id, absorbed_node_ids, identity_edge_id, reason,
                    evidence_snapshot, merged_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    history_id,
                    merged_node_id,
                    json.dumps(absorbed_ids),
                    effective_edge_id,  # v0.6: 透传(可能为 None,向后兼容)
                    reason,
                    json.dumps(evidence_snapshot_dict, ensure_ascii=False),
                    now,
                ),
            )

            return {
                "merged_node_id": merged_node_id,
                "absorbed_node_ids": absorbed_ids,
                "merge_history_id": history_id,
                "identity_edge_id": effective_edge_id,  # v0.6: 返回关联的 edge
            }

    @mcp.tool()
    @with_hard_constraints(NodeUnmergeInput, "node_unmerge")
    def node_unmerge(
        node_id: str,
        merge_event_index: int | None = None,
    ) -> dict:
        """拆分已合并节点。简化实现：撤销最近一次归并的 canonical_id 标记。

        注意：edges 的硬迁移不可逆（合并时 source_id/target_id 已物理改写）；
        本工具仅恢复 canonical_id 标记，不恢复边。
        """
        try:
            NodeUnmergeInput(node_id=node_id, merge_event_index=merge_event_index)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            current = _get_node(db, node_id)
            if current is None:
                return {"error": "not_found", "detail": f"node {node_id} not found"}

            if merge_event_index is None:
                row = db.execute(
                    "SELECT * FROM merge_history WHERE merged_node_id = ? ORDER BY merged_at DESC LIMIT 1",
                    (node_id,),
                ).fetchone()
            else:
                rows = db.execute(
                    "SELECT * FROM merge_history WHERE merged_node_id = ? ORDER BY merged_at ASC",
                    (node_id,),
                ).fetchall()
                if merge_event_index < 0 or merge_event_index >= len(rows):
                    return {"error": "invalid_index", "detail": "merge_event_index out of range"}
                row = rows[merge_event_index]

            if row is None:
                return {"error": "no_merge_history", "detail": f"node {node_id} has no merge history"}

            absorbed_ids = json.loads(row["absorbed_node_ids"])
            now = now_iso()
            restored = []
            for absorbed_id in absorbed_ids:
                db.execute(
                    "UPDATE nodes SET canonical_id = NULL, last_updated = ? WHERE id = ?",
                    (now, absorbed_id),
                )
                restored.append(absorbed_id)

            return {
                "merged_node_id": node_id,
                "restored_node_ids": restored,
                "note": "unmerge cleared canonical_id only; edges migrated during merge are not restored",
            }
