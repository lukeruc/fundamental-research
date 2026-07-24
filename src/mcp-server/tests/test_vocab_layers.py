"""vocab 三层校验测试 + fact_upsert 自适应置信度测试。"""

from __future__ import annotations

import pytest

from investigation_graph.vocab import (
    validate_against_vocabulary,
    validate_metric,
    vocabulary_names,
)


# ---------------------------------------------------------------------------
# metrics 三层校验
# ---------------------------------------------------------------------------


def test_metric_core_layer_match():
    layer, extra = validate_metric("revenue")
    assert layer == "core"
    assert extra == {}


def test_metric_core_full_set():
    """core 集合的关键字段都命中。"""
    for m in [
        "revenue", "net_profit", "total_assets", "operating_cash_flow",
        "total_shares", "restricted_shares", "dividend_total",
        "guarantee_balance", "litigation_amount_in_dispute", "rd_capitalization_ratio",
        "auditor_firm", "kam_list", "goodwill_impairment_provision",
        "contingent_liability",
    ]:
        layer, _ = validate_metric(m)
        assert layer == "core", f"{m} 应在 core"


def test_metric_extension_prefix_match():
    """extensions 前缀命中。"""
    layer, extra = validate_metric("accounting_policy_revenue_recognition")
    assert layer == "extension"
    assert extra["prefix"] == "accounting_policy_"

    layer, _ = validate_metric("segment_revenue_pig_farming")
    assert layer == "extension"

    layer, _ = validate_metric("kam_goodwill_impairment")
    assert layer == "extension"

    layer, _ = validate_metric("guarantee_detail_xxx")
    assert layer == "extension"

    layer, _ = validate_metric("litigation_detail_2024_case_001")
    assert layer == "extension"


def test_metric_custom_prefix_match():
    """custom 前缀命中,extra 含 force_confidence + needs_review。"""
    layer, extra = validate_metric("custom_esop_share_count")
    assert layer == "custom"
    assert extra["force_confidence"] == "low"
    assert extra["needs_review"] is True


def test_metric_derived_blocklist_exact():
    """派生量黑名单(精确)拒绝。"""
    for m in ["gross_margin", "roe", "roa", "net_margin", "debt_to_asset",
              "yoy_revenue", "ttm_net_profit"]:
        layer, extra = validate_metric(m)
        assert layer == "rejected"
        assert "derived" in extra["reason"]


def test_metric_derived_blocklist_pattern():
    """派生量黑名单(正则模式)拒绝。"""
    for m in ["gross_margin_xxx", "roe_xxx", "yoy_revenue_xxx", "ttm_xxx", "cagr_revenue"]:
        layer, extra = validate_metric(m)
        assert layer == "rejected", f"{m} 应被 derived_blocklist 拒"


def test_metric_unknown_rejected():
    """既不在 core/extensions/custom 也不在黑名单 → 拒绝。"""
    layer, extra = validate_metric("bogus_metric_no_prefix")
    assert layer == "rejected"
    assert extra["reason"] == "unknown_metric"
    assert "custom_" in extra["suggestion"]


def test_validate_against_vocabulary_metrics_routes_to_layers():
    """validate_against_vocabulary(metrics) 走分层校验。"""
    assert validate_against_vocabulary("revenue", "metrics") is True
    assert validate_against_vocabulary("custom_xxx", "metrics") is True
    assert validate_against_vocabulary("accounting_policy_revenue", "metrics") is True
    assert validate_against_vocabulary("gross_margin", "metrics") is False
    assert validate_against_vocabulary("bogus", "metrics") is False


# ---------------------------------------------------------------------------
# 其他词表仍是封闭枚举
# ---------------------------------------------------------------------------


def test_entity_types_still_closed():
    assert validate_against_vocabulary("company_listed", "entity-types") is True
    assert validate_against_vocabulary("bogus_type", "entity-types") is False


def test_gap_reasons_v2_added():
    """v2 新增的 gap-reason 在词表内。"""
    reasons = vocabulary_names("gap-reasons")
    assert "partial" in reasons
    assert "vocab_missing" in reasons
    assert "scope_limited" in reasons
    assert "not_found" in reasons  # 旧的也保留


def test_uncertainty_kinds_v2_added():
    kinds = vocabulary_names("uncertainty-kinds")
    assert "vocab_fallback" in kinds
    assert "conflicting" in kinds  # 旧的也保留


# ---------------------------------------------------------------------------
# fact_upsert 适配 custom 层(集成测试)
# ---------------------------------------------------------------------------


def test_fact_upsert_custom_metric_forces_low_confidence(tools, fresh_case_with_session):
    """custom_xxx metric 写入后,confidence 强制 low + params.needs_review=True。"""
    node = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=node["node_id"],
        metric="custom_esop_share_count",
        period="2025",
        value=12345,
        confidence="high",  # 即使传入 high,custom 层应强制覆盖为 low
    )
    assert "error" not in result
    assert result["confidence"] == "low"
    assert result["params"]["needs_review"] is True
    assert result["params"]["vocab_layer"] == "custom"
    assert result["vocab_layer"] == "custom"


def test_fact_upsert_extension_metric_keeps_confidence(tools, fresh_case_with_session):
    """extension 前缀的 metric 不强制 low,confidence 按调用方传入。"""
    node = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=node["node_id"],
        metric="accounting_policy_revenue_recognition",
        period="2025",
        value=None,
        params={"text": "客户取得控制权时确认收入"},
        confidence="high",
    )
    assert "error" not in result
    assert result["confidence"] == "high"
    assert result["vocab_layer"] == "extension"
    assert "needs_review" not in result["params"]


def test_fact_upsert_core_metric_no_modification(tools, fresh_case_with_session):
    """core metric 不动 confidence 与 params。"""
    node = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=node["node_id"],
        metric="revenue",
        period="2025",
        value=1e10,
        confidence="high",
    )
    assert "error" not in result
    assert result["confidence"] == "high"
    assert result["vocab_layer"] == "core"
    assert result["params"] == {}


def test_fact_upsert_derived_metric_rejected(tools, fresh_case_with_session):
    """派生量被拒,返回 invalid_metric。"""
    node = tools["node_create"](type="company_listed", name="X")
    result = tools["fact_upsert"](
        entity_id=node["node_id"],
        metric="gross_margin",
        period="2025",
        value=0.91,
    )
    assert result["error"] == "invalid_metric"
    assert "派生量" in result["detail"] or "derived" in result["detail"]
