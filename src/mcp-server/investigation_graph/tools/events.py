"""事件工具：event_create, event_get, event_list, event_timeline。

events 是独立事件对象，与 facts（时序观测）不同——events 描述"某时点发生的某事"。
type 必须在 event-types 词表内。
"""

from __future__ import annotations

import json
import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    EventCreateInput,
    EventGetInput,
    EventListInput,
)
from investigation_graph.tools._common import with_hard_constraints
from investigation_graph.tools.nodes import _insert_source_chain
from investigation_graph.vocab import validate_against_vocabulary


def _event_row_to_dict(row) -> dict:
    d = dict(row)
    d["related_ids"] = json.loads(d.get("related_ids") or "[]")
    d["params"] = json.loads(d.get("params") or "{}")
    d["anomaly_flags"] = json.loads(d.get("anomaly_flags") or "[]")
    return d


def register_event_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    @with_hard_constraints(EventCreateInput, "event_create")
    def event_create(
        at: str,
        type: str,
        primary_entity_id: str | None = None,
        related_ids: list[str] | None = None,
        summary: str = "",
        params: dict | None = None,
        disclosed_at: str | None = None,
        confidence: str = "medium",
        source_chain_entry: dict | None = None,
    ) -> dict:
        """创建事件。type 必须在 event-types 词表内。"""
        try:
            EventCreateInput(
                at=at,
                type=type,
                primary_entity_id=primary_entity_id,
                related_ids=related_ids,
                summary=summary,
                params=params,
                disclosed_at=disclosed_at,
                confidence=confidence,
                source_chain_entry=source_chain_entry,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        if not validate_against_vocabulary(type, "event-types"):
            return {"error": "invalid_type", "detail": f"type '{type}' not in event-types vocabulary"}

        event_id = str(uuid.uuid4())
        now = now_iso()
        related_json = json.dumps(related_ids or [])
        params_json = json.dumps(params or {})

        with db_connection(db_path) as db:
            if primary_entity_id is not None:
                entity = db.execute(
                    "SELECT id FROM nodes WHERE id = ?", (primary_entity_id,)
                ).fetchone()
                if entity is None:
                    return {"error": "invalid_reference", "detail": f"primary_entity_id {primary_entity_id} not found"}

            db.execute(
                """INSERT INTO events
                   (id, at, disclosed_at, type, primary_entity_id, related_ids,
                    summary, params, confidence, first_seen, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id, at, disclosed_at, type, primary_entity_id, related_json,
                    summary, params_json, confidence, now, now,
                ),
            )
            if source_chain_entry:
                _insert_source_chain(db, source_chain_entry, "event", event_id)

            return {
                "event_id": event_id,
                "at": at,
                "disclosed_at": disclosed_at,
                "type": type,
                "primary_entity_id": primary_entity_id,
                "related_ids": related_ids or [],
                "summary": summary,
                "params": params or {},
                "confidence": confidence,
            }

    @mcp.tool()
    @with_hard_constraints(EventGetInput, "event_get")
    def event_get(event_id: str) -> dict:
        """读取单条事件。"""
        try:
            EventGetInput(event_id=event_id)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            row = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if row is None:
                return {"error": "not_found", "detail": f"event {event_id} not found"}
            return _event_row_to_dict(row)

    @mcp.tool()
    @with_hard_constraints(EventListInput, "event_list")
    def event_list(
        entity_id: str | None = None,
        type: str | None = None,
        from_at: str | None = None,
        to_at: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """按条件列出事件。entity_id 既匹配 primary_entity_id 也匹配 related_ids JSON 数组。"""
        try:
            EventListInput(
                entity_id=entity_id, type=type, from_at=from_at, to_at=to_at, limit=limit
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        conditions: list[str] = []
        params: list = []
        if entity_id is not None:
            conditions.append("(primary_entity_id = ? OR ? IN (SELECT value FROM json_each(related_ids)))")
            params.extend([entity_id, entity_id])
        if type is not None:
            conditions.append("type = ?")
            params.append(type)
        if from_at is not None:
            conditions.append("at >= ?")
            params.append(from_at)
        if to_at is not None:
            conditions.append("at <= ?")
            params.append(to_at)
        where = " AND ".join(conditions) if conditions else "1=1"
        params.append(limit)

        with db_connection(db_path) as db:
            rows = db.execute(
                f"SELECT * FROM events WHERE {where} ORDER BY at DESC LIMIT ?",
                params,
            ).fetchall()
            return [_event_row_to_dict(r) for r in rows]

    @mcp.tool()
    @with_hard_constraints(EventListInput, "event_timeline")
    def event_timeline(
        entity_id: str,
        from_at: str | None = None,
        to_at: str | None = None,
    ) -> list[dict]:
        """某 entity 的多类型事件时间轴（at 升序）。"""
        try:
            EventListInput(entity_id=entity_id, from_at=from_at, to_at=to_at)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        conditions = ["(primary_entity_id = ? OR ? IN (SELECT value FROM json_each(related_ids)))"]
        params: list = [entity_id, entity_id]
        if from_at is not None:
            conditions.append("at >= ?")
            params.append(from_at)
        if to_at is not None:
            conditions.append("at <= ?")
            params.append(to_at)
        where = " AND ".join(conditions)

        with db_connection(db_path) as db:
            rows = db.execute(
                f"SELECT * FROM events WHERE {where} ORDER BY at ASC",
                params,
            ).fetchall()
            return [_event_row_to_dict(r) for r in rows]
