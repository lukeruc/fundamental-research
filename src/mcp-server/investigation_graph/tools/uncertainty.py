"""不确定性工具：uncertainty_create, uncertainty_list, uncertainty_by_kind。

uncertainty 标记图谱对象的"互相矛盾 / 单源未验证 / 推理得出 / 身份可疑 / 抽取低置信"。
与 gaps（"应该有但没有"）正交——uncertainty 是"已有但可疑"。
"""

from __future__ import annotations

import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    UncertaintyByKindInput,
    UncertaintyCreateInput,
    UncertaintyListInput,
)
from investigation_graph.vocab import validate_against_vocabulary
from investigation_graph.tools._common import with_hard_constraints


def _uncertainty_row_to_dict(row) -> dict:
    return dict(row)


def register_uncertainty_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    @with_hard_constraints(UncertaintyCreateInput, "uncertainty_create")
    def uncertainty_create(
        kind: str,
        target_type: str,
        target_id: str,
        detail: str = "",
        severity: float = 0.5,
    ) -> dict:
        """标记某图谱对象的不确定性。kind 在 uncertainty-kinds 词表内。"""
        try:
            UncertaintyCreateInput(
                kind=kind, target_type=target_type, target_id=target_id,
                detail=detail, severity=severity,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        if not validate_against_vocabulary(kind, "uncertainty-kinds"):
            return {"error": "invalid_kind", "detail": f"kind '{kind}' not in uncertainty-kinds vocabulary"}

        unc_id = str(uuid.uuid4())
        now = now_iso()

        with db_connection(db_path) as db:
            db.execute(
                """INSERT INTO uncertainty
                   (id, kind, target_type, target_id, detail, severity, first_seen, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (unc_id, kind, target_type, target_id, detail, severity, now, now),
            )

            return {
                "uncertainty_id": unc_id,
                "kind": kind,
                "target_type": target_type,
                "target_id": target_id,
                "detail": detail,
                "severity": severity,
            }

    @mcp.tool()
    @with_hard_constraints(UncertaintyListInput, "uncertainty_list")
    def uncertainty_list(target_type: str, target_id: str) -> list[dict]:
        """列出某对象的所有不确定性记录。"""
        try:
            UncertaintyListInput(target_type=target_type, target_id=target_id)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        with db_connection(db_path) as db:
            rows = db.execute(
                "SELECT * FROM uncertainty WHERE target_type=? AND target_id=? ORDER BY last_updated DESC",
                (target_type, target_id),
            ).fetchall()
            return [_uncertainty_row_to_dict(r) for r in rows]

    @mcp.tool()
    @with_hard_constraints(UncertaintyByKindInput, "uncertainty_by_kind")
    def uncertainty_by_kind(kind: str) -> list[dict]:
        """按 kind 全局聚合不确定性。"""
        try:
            UncertaintyByKindInput(kind=kind)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        with db_connection(db_path) as db:
            rows = db.execute(
                "SELECT * FROM uncertainty WHERE kind=? ORDER BY last_updated DESC",
                (kind,),
            ).fetchall()
            return [_uncertainty_row_to_dict(r) for r in rows]
