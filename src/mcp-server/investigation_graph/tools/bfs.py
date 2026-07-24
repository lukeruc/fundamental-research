"""BFS 调度工具。

bfs_queue 表持久化 T3 BFS 调度状态，配合 nodes.exploration_status 双表达。
关键约定：bfs_mark_done 同时把 nodes.exploration_status 推进到 'explored'，
保持两表一致（implementation.md §十一开放问题 4 的解决）。
"""

from __future__ import annotations

import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    BfsEnqueueInput,
    BfsMarkDoneInput,
    BfsMarkFailedInput,
    BfsMarkProcessingInput,
    BfsNextInput,
    BfsResetRoundInput,
)

MAX_RETRY = 3


def _row_to_dict(row) -> dict:
    return dict(row)


def register_bfs_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def bfs_enqueue(
        node_id: str,
        round: int,
        parent_node_id: str | None = None,
        parent_edge_id: str | None = None,
    ) -> dict:
        """把一个节点加入 BFS 队列。同一 (node_id, round) 已存在则不重复入队。"""
        try:
            BfsEnqueueInput(
                node_id=node_id, round=round,
                parent_node_id=parent_node_id, parent_edge_id=parent_edge_id,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        now = now_iso()
        queue_id = str(uuid.uuid4())

        with db_connection(db_path) as db:
            node = db.execute(
                "SELECT id, canonical_id FROM nodes WHERE id = ?", (node_id,)
            ).fetchone()
            if node is None:
                return {"error": "invalid_reference", "detail": f"node_id {node_id} not found"}

            # v0.6:被吸收的 node 自动重定向到主节点(canonical_id)
            # 设计理由:重定向无感,避免 v0.6 归并后 BFS 漏调主节点的关联;
            # dedup 检查在重定向之后,自动避免重复入队。
            redirected_from = None
            if node["canonical_id"] is not None:
                redirected_from = node_id
                node_id = node["canonical_id"]

            # parent_node_id 同样处理(若传了被吸收的 node 作为 parent)
            redirected_parent_from = None
            if parent_node_id is not None:
                parent_row = db.execute(
                    "SELECT canonical_id FROM nodes WHERE id = ?", (parent_node_id,)
                ).fetchone()
                if parent_row is not None and parent_row["canonical_id"] is not None:
                    redirected_parent_from = parent_node_id
                    parent_node_id = parent_row["canonical_id"]

            existing = db.execute(
                "SELECT id FROM bfs_queue WHERE node_id=? AND round=?",
                (node_id, round),
            ).fetchone()
            if existing:
                return {"queue_id": existing["id"], "created": False, "deduplicated": True}

            db.execute(
                """INSERT INTO bfs_queue
                   (id, node_id, round, status, enqueued_at,
                    parent_node_id, parent_edge_id)
                   VALUES (?, ?, ?, 'pending', ?, ?, ?)""",
                (queue_id, node_id, round, now, parent_node_id, parent_edge_id),
            )

            result = {"queue_id": queue_id, "created": True, "deduplicated": False}
            # v0.6:重定向信息放入 warnings 供调用方审计
            warnings = []
            if redirected_from:
                warnings.append(
                    f"node_id 重定向:{redirected_from} → {node_id}(已被归并吸收,改入队主节点)"
                )
            if redirected_parent_from:
                warnings.append(
                    f"parent_node_id 重定向:{redirected_parent_from} → {parent_node_id}(已被归并吸收)"
                )
            if warnings:
                result["warnings"] = warnings
            return result

    @mcp.tool()
    def bfs_next(round: int, limit: int = 10) -> list[dict]:
        """取出本轮 pending 项，并事务内批量置为 processing（避免并发抢同一批）。"""
        try:
            BfsNextInput(round=round, limit=limit)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        now = now_iso()
        with db_connection(db_path) as db:
            rows = db.execute(
                "SELECT * FROM bfs_queue WHERE round=? AND status='pending' "
                "ORDER BY enqueued_at ASC LIMIT ?",
                (round, limit),
            ).fetchall()
            if not rows:
                return []

            ids = [r["id"] for r in rows]
            placeholders = ", ".join("?" for _ in ids)
            db.execute(
                f"UPDATE bfs_queue SET status='processing', dequeued_at=? "
                f"WHERE id IN ({placeholders})",
                [now] + ids,
            )

            # 同时把 nodes.exploration_status 推进到 'exploring'
            node_ids = [r["node_id"] for r in rows]
            uniq_node_ids = list(set(node_ids))
            node_placeholders = ", ".join("?" for _ in uniq_node_ids)
            db.execute(
                f"UPDATE nodes SET exploration_status='exploring', last_updated=? "
                f"WHERE id IN ({node_placeholders})",
                [now] + uniq_node_ids,
            )

            # 返回更新后的行（status='processing'）
            updated_rows = db.execute(
                f"SELECT * FROM bfs_queue WHERE id IN ({placeholders}) "
                f"ORDER BY enqueued_at ASC",
                ids,
            ).fetchall()
            return [_row_to_dict(r) for r in updated_rows]

    @mcp.tool()
    def bfs_mark_processing(ids: list[str]) -> dict:
        """批量置为 processing（用于显式抢占，bfs_next 内部已自动调用）。"""
        try:
            BfsMarkProcessingInput(ids=ids)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        now = now_iso()
        with db_connection(db_path) as db:
            placeholders = ", ".join("?" for _ in ids)
            db.execute(
                f"UPDATE bfs_queue SET status='processing', dequeued_at=? "
                f"WHERE id IN ({placeholders})",
                [now] + ids,
            )
            return {"marked": len(ids)}

    @mcp.tool()
    def bfs_mark_done(node_id: str) -> dict:
        """标记某节点本轮已完成。同时推进 nodes.exploration_status='explored'。"""
        try:
            BfsMarkDoneInput(node_id=node_id)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        now = now_iso()
        with db_connection(db_path) as db:
            row = db.execute(
                "SELECT * FROM bfs_queue WHERE node_id=? AND status='processing' "
                "ORDER BY dequeued_at DESC LIMIT 1",
                (node_id,),
            ).fetchone()
            if row is None:
                return {"error": "not_found", "detail": f"no processing queue item for node {node_id}"}

            db.execute(
                "UPDATE bfs_queue SET status='done', completed_at=? WHERE id=?",
                (now, row["id"]),
            )
            db.execute(
                "UPDATE nodes SET exploration_status='explored', last_updated=? WHERE id=?",
                (now, node_id),
            )
            return {"queue_id": row["id"], "node_id": node_id, "status": "done"}

    @mcp.tool()
    def bfs_mark_failed(node_id: str, reason: str = "") -> dict:
        """标记某节点本轮失败。retry_count 超 MAX_RETRY 转 failed，否则回 pending 等重试。"""
        try:
            BfsMarkFailedInput(node_id=node_id, reason=reason)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        now = now_iso()
        with db_connection(db_path) as db:
            row = db.execute(
                "SELECT * FROM bfs_queue WHERE node_id=? AND status='processing' "
                "ORDER BY dequeued_at DESC LIMIT 1",
                (node_id,),
            ).fetchone()
            if row is None:
                return {"error": "not_found", "detail": f"no processing queue item for node {node_id}"}

            new_retry = row["retry_count"] + 1
            if new_retry >= MAX_RETRY:
                db.execute(
                    "UPDATE bfs_queue SET status='failed', retry_count=?, failure_reason=? WHERE id=?",
                    (new_retry, reason, row["id"]),
                )
                final_status = "failed"
            else:
                db.execute(
                    "UPDATE bfs_queue SET status='pending', retry_count=?, failure_reason=? WHERE id=?",
                    (new_retry, reason, row["id"]),
                )
                final_status = "pending"

            return {
                "queue_id": row["id"],
                "node_id": node_id,
                "status": final_status,
                "retry_count": new_retry,
                "reason": reason,
            }

    @mcp.tool()
    def bfs_progress() -> list[dict]:
        """按 (round, status) 聚合的进度报告。"""
        try:
            db_path = get_active_case()
        except NoActiveCaseError as exc:
            return [{"error": "no_active_db", "detail": str(exc)}]

        with db_connection(db_path) as db:
            rows = db.execute(
                "SELECT round, status, COUNT(*) as cnt "
                "FROM bfs_queue GROUP BY round, status ORDER BY round, status"
            ).fetchall()
            return [_row_to_dict(r) for r in rows]

    @mcp.tool()
    def bfs_reset_round(round: int) -> dict:
        """异常恢复用：把某轮 processing 全部重置为 pending。"""
        try:
            BfsResetRoundInput(round=round)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            cur = db.execute(
                "UPDATE bfs_queue SET status='pending', dequeued_at=NULL "
                "WHERE round=? AND status='processing'",
                (round,),
            )
            return {"round": round, "reset_count": cur.rowcount}
