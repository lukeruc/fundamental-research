"""事实工具：fact_upsert, fact_get, fact_series。

facts 表是时序事实——按 (entity_id, metric, period) 唯一。
UPSERT 语义：已存在则更新 value/params/as_reported_at/confidence。
metric 必须在 metrics 词表内（仅原始字段，派生指标被拒绝）。
"""

from __future__ import annotations

import json
import uuid

from mcp.server import FastMCP

from investigation_graph.db import NoActiveCaseError, db_connection, get_active_case, now_iso
from investigation_graph.models import (
    FactGetInput,
    FactSeriesInput,
    FactUpsertInput,
)
from investigation_graph.tools._common import with_hard_constraints
from investigation_graph.tools.nodes import _insert_source_chain
from investigation_graph.vocab import validate_against_vocabulary


def _fact_row_to_dict(row) -> dict:
    d = dict(row)
    d["params"] = json.loads(d.get("params") or "{}")
    return d


def register_fact_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    @with_hard_constraints(FactUpsertInput, "fact_upsert")
    def fact_upsert(
        entity_id: str,
        metric: str,
        period: str,
        value: float | None = None,
        unit: str = "",
        scale: str = "",
        params: dict | None = None,
        as_reported_at: str | None = None,
        confidence: str = "medium",
        source_chain_entry: dict | None = None,
    ) -> dict:
        """UPSERT 一条事实。(entity_id, metric, period) 唯一。metric 走三层校验:
        core(精确匹配)、extension(前缀匹配)、custom(强制 low + needs_review)、
        derived_blocklist(拒绝)。
        """
        try:
            FactUpsertInput(
                entity_id=entity_id,
                metric=metric,
                period=period,
                value=value,
                unit=unit,
                scale=scale,
                params=params,
                as_reported_at=as_reported_at,
                confidence=confidence,
                source_chain_entry=source_chain_entry,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        # 三层词表校验
        from investigation_graph.vocab import validate_metric
        layer, extra = validate_metric(metric)
        if layer == "rejected":
            return {
                "error": "invalid_metric",
                "detail": (
                    f"metric '{metric}' 拒绝入库({extra.get('reason', 'unknown')})。"
                    f"建议:{extra.get('suggestion', '')}"
                ),
            }

        # custom 层强制低置信度 + needs_review 标记
        final_params = dict(params or {})
        final_confidence = confidence
        custom_note = None
        if layer == "custom":
            if extra.get("force_confidence"):
                final_confidence = extra["force_confidence"]
            if extra.get("needs_review"):
                final_params["needs_review"] = True
                final_params["vocab_layer"] = "custom"
            custom_note = "auto_confidence=low, needs_review=true"

        now = now_iso()
        params_json = json.dumps(final_params)
        fact_id = str(uuid.uuid4())

        with db_connection(db_path) as db:
            entity = db.execute(
                "SELECT id FROM nodes WHERE id = ?", (entity_id,)
            ).fetchone()
            if entity is None:
                return {"error": "invalid_reference", "detail": f"entity_id {entity_id} not found"}

            existing = db.execute(
                "SELECT id FROM facts WHERE entity_id=? AND metric=? AND period=?",
                (entity_id, metric, period),
            ).fetchone()

            if existing:
                fact_id = existing["id"]
                db.execute(
                    """UPDATE facts
                       SET value=?, unit=?, scale=?, params=?, as_reported_at=?,
                           confidence=?, last_updated=?
                       WHERE id=?""",
                    (value, unit, scale, params_json, as_reported_at, final_confidence, now, fact_id),
                )
                created = False
            else:
                db.execute(
                    """INSERT INTO facts
                       (id, entity_id, metric, period, value, unit, scale, params,
                        as_reported_at, confidence, first_seen, last_updated)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        fact_id, entity_id, metric, period, value, unit, scale, params_json,
                        as_reported_at, final_confidence, now, now,
                    ),
                )
                created = True

            if source_chain_entry:
                _insert_source_chain(db, source_chain_entry, "fact", fact_id)

            return {
                "fact_id": fact_id,
                "entity_id": entity_id,
                "metric": metric,
                "period": period,
                "value": value,
                "unit": unit,
                "scale": scale,
                "params": final_params,
                "as_reported_at": as_reported_at,
                "confidence": final_confidence,
                "vocab_layer": layer,
                "vocab_note": custom_note,
                "created": created,
            }

    @mcp.tool()
    @with_hard_constraints(FactGetInput, "fact_get")
    def fact_get(entity_id: str, metric: str, period: str) -> dict:
        """读取单条事实。"""
        try:
            FactGetInput(entity_id=entity_id, metric=metric, period=period)
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return {"error": "no_active_db", "detail": str(exc)}
            return {"error": "invalid_input", "detail": str(exc)}

        with db_connection(db_path) as db:
            row = db.execute(
                "SELECT * FROM facts WHERE entity_id=? AND metric=? AND period=?",
                (entity_id, metric, period),
            ).fetchone()
            if row is None:
                return {"error": "not_found", "detail": f"fact ({entity_id}, {metric}, {period}) not found"}
            return _fact_row_to_dict(row)

    @mcp.tool()
    @with_hard_constraints(FactSeriesInput, "fact_series")
    def fact_series(
        entity_id: str,
        metric: str,
        from_period: str | None = None,
        to_period: str | None = None,
    ) -> list[dict]:
        """读取某 entity × metric 的时序事实（period 字典序排序）。"""
        try:
            FactSeriesInput(
                entity_id=entity_id, metric=metric,
                from_period=from_period, to_period=to_period,
            )
            db_path = get_active_case()
        except Exception as exc:
            if isinstance(exc, NoActiveCaseError):
                return [{"error": "no_active_db", "detail": str(exc)}]
            return [{"error": "invalid_input", "detail": str(exc)}]

        conditions = ["entity_id = ?", "metric = ?"]
        params: list = [entity_id, metric]
        if from_period is not None:
            conditions.append("period >= ?")
            params.append(from_period)
        if to_period is not None:
            conditions.append("period <= ?")
            params.append(to_period)
        where = " AND ".join(conditions)

        with db_connection(db_path) as db:
            rows = db.execute(
                f"SELECT * FROM facts WHERE {where} ORDER BY period",
                params,
            ).fetchall()
            return [_fact_row_to_dict(r) for r in rows]
