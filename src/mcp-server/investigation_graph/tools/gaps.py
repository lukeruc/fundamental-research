"""缺口工具：gap_create, gap_list, gap_update。

gaps 显式记录"应该有但没有"的信息。reason 在 schema CHECK 约束之内
（与 gap-reasons 词表一一对应），工具层额外做词表校验以保持一致。
"""

from __future__ import annotations

import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    GapCreateInput,
    GapListInput,
    GapUpdateInput,
)
from investigation_graph.vocab import validate_against_vocabulary
from investigation_graph.tools._common import with_hard_constraints


def _gap_row_to_dict(row) -> dict:
    return dict(row)


def register_gap_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    @with_hard_constraints(GapCreateInput, "gap_create")
    def gap_create(
        expected_field: str,
        reason: str,
        entity_id: str | None = None,
        detail: str = "",
        severity: str = "medium",
    ) -> dict:
        """创建一条缺口记录。entity_id 为 NULL 时表示全局缺口。"""
        try:
            GapCreateInput(
                entity_id=entity_id,
                expected_field=expected_field,
                reason=reason,
                detail=detail,
                severity=severity,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        if not validate_against_vocabulary(reason, "gap-reasons"):
            return {"error": "invalid_reason", "detail": f"reason '{reason}' not in gap-reasons vocabulary"}

        gap_id = str(uuid.uuid4())
        now = now_iso()

        with db_connection(db_path) as db:
            if entity_id is not None:
                entity = db.execute(
                    "SELECT id FROM nodes WHERE id = ?", (entity_id,)
                ).fetchone()
                if entity is None:
                    return {"error": "invalid_reference", "detail": f"entity_id {entity_id} not found"}

            db.execute(
                """INSERT INTO gaps
                   (id, entity_id, expected_field, reason, detail, severity, first_seen, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (gap_id, entity_id, expected_field, reason, detail, severity, now, now),
            )

            return {
                "gap_id": gap_id,
                "entity_id": entity_id,
                "expected_field": expected_field,
                "reason": reason,
                "detail": detail,
                "severity": severity,
            }

    @mcp.tool()
    @with_hard_constraints(GapListInput, "gap_list")
    def gap_list(
        entity_id: str | None = None,
        reason: str | None = None,
    ) -> list[dict]:
        """列出缺口。两个过滤条件可独立或组合使用。"""
        try:
            GapListInput(entity_id=entity_id, reason=reason)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        conditions: list[str] = []
        params: list = []
        if entity_id is not None:
            conditions.append("entity_id = ?")
            params.append(entity_id)
        if reason is not None:
            conditions.append("reason = ?")
            params.append(reason)
        where = " AND ".join(conditions) if conditions else "1=1"

        with db_connection(db_path) as db:
            rows = db.execute(
                f"SELECT * FROM gaps WHERE {where} ORDER BY last_updated DESC",
                params,
            ).fetchall()
            return [_gap_row_to_dict(r) for r in rows]

    @mcp.tool()
    @with_hard_constraints(GapUpdateInput, "gap_update")
    def gap_update(
        gap_id: str,
        detail: str | None = None,
        severity: str | None = None,
        reason: str | None = None,
    ) -> dict:
        """增量更新缺口。"""
        try:
            GapUpdateInput(gap_id=gap_id, detail=detail, severity=severity, reason=reason)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        if reason is not None and not validate_against_vocabulary(reason, "gap-reasons"):
            return {"error": "invalid_reason", "detail": f"reason '{reason}' not in gap-reasons vocabulary"}

        with db_connection(db_path) as db:
            existing = db.execute("SELECT * FROM gaps WHERE id = ?", (gap_id,)).fetchone()
            if existing is None:
                return {"error": "not_found", "detail": f"gap {gap_id} not found"}

            fields: dict[str, object] = {}
            if detail is not None:
                fields["detail"] = detail
            if severity is not None:
                fields["severity"] = severity
            if reason is not None:
                fields["reason"] = reason

            if not fields:
                return _gap_row_to_dict(existing)

            sets = ", ".join(f"{c} = ?" for c in fields)
            params = list(fields.values()) + [now_iso(), gap_id]
            db.execute(f"UPDATE gaps SET {sets}, last_updated = ? WHERE id = ?", params)

            row = db.execute("SELECT * FROM gaps WHERE id = ?", (gap_id,)).fetchone()
            return _gap_row_to_dict(row)
