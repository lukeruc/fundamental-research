"""financial_etl 端到端测试,用真实茅台 2023 parquet 数据。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "skill" / "fundamental-research" / "scripts"


def _load_financial_etl():
    """financial_etl.py 位于非包目录下,通过 spec 加载。"""
    spec = importlib.util.spec_from_file_location(
        "financial_etl", SCRIPTS_DIR / "financial_etl.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["financial_etl"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def etl():
    return _load_financial_etl()


# ---------------------------------------------------------------------------
# convert_period / convert_announce_date 单测
# ---------------------------------------------------------------------------


def test_convert_period_quarters(etl):
    assert etl.convert_period("20240331") == "2024Q1"
    assert etl.convert_period("20240630") == "2024H1"
    assert etl.convert_period("20240930") == "2024Q3"
    assert etl.convert_period("20241231") == "2024"


def test_convert_period_invalid(etl):
    with pytest.raises(ValueError):
        etl.convert_period("20240115")  # 非标准报告期
    with pytest.raises(ValueError):
        etl.convert_period("bad")


def test_convert_announce_date(etl):
    assert etl.convert_announce_date("20230425") == "2023-04-25"
    assert etl.convert_announce_date(20230425) == "2023-04-25"
    assert etl.convert_announce_date(None) is None
    assert etl.convert_announce_date(float("nan")) is None
    assert etl.convert_announce_date("00000000") is None


# ---------------------------------------------------------------------------
# run_etl 端到端,真实茅台 2023 数据
# ---------------------------------------------------------------------------


def test_run_etl_no_active_case_returns_error(etl):
    result = etl.run_etl("600519.SH", "fake_entity_id", years=[2023])
    assert result["error"] == "no_active_db"


def test_run_etl_real_maotai_2023(etl, tools, fresh_case_with_session):
    # 准备根实体
    node = tools["node_create"](type="company_listed", name="贵州茅台", usci="U600519")
    entity_id = node["node_id"]

    result = etl.run_etl("600519.SH", entity_id, years=[2023])
    assert "error" not in result, f"unexpected error: {result}"

    # income 2023 应有 4 行（Q1/H1/Q3/年报）× 13 字段 = 52 条（减去 NaN）
    income_stats = next(s for s in result["statements"]["income"] if s["year"] == 2023)
    assert income_stats["rows"] == 4
    assert income_stats["written"] > 0

    # 反查茅台 2023 营收（应与公开数据 0% 差异,约 1505 亿）
    rev = tools["fact_get"](entity_id=entity_id, metric="revenue", period="2023")
    assert rev["value"] is not None
    assert 1.4e11 < rev["value"] < 1.6e11  # 1400-1600 亿
    assert rev["unit"] == "CNY"
    assert rev["scale"] == "yuan"

    # 反查茅台 2023 归母净利（约 747 亿）
    np_parent = tools["fact_get"](entity_id=entity_id, metric="net_profit_parent", period="2023")
    assert np_parent["value"] is not None
    assert 7e10 < np_parent["value"] < 8e10

    # period 时序正确
    series = tools["fact_series"](entity_id=entity_id, metric="revenue")
    periods = [f["period"] for f in series]
    assert periods == ["2023", "2023H1", "2023Q1", "2023Q3"]  # 字典序：纯年串排在 H/Q 前

    # balance 母公司口径警告进 source_chain
    bal_with_warn = []
    from investigation_graph.db import db_connection
    with db_connection() as db:
        rows = db.execute(
            "SELECT discovery_context FROM source_chains "
            "WHERE source_name LIKE 'balance_%' LIMIT 1"
        ).fetchall()
        bal_with_warn = [r["discovery_context"] for r in rows if r["discovery_context"]]
    assert bal_with_warn, "balance 表 source_chain 必须含母公司口径警告"
    assert "母公司口径" in bal_with_warn[0]


def test_run_etl_idempotent(etl, tools, fresh_case_with_session):
    """重复跑应幂等(UPSERT),不产生重复 fact。"""
    node = tools["node_create"](type="company_listed", name="贵州茅台")
    entity_id = node["node_id"]

    etl.run_etl("600519.SH", entity_id, years=[2023])
    first_rev = tools["fact_get"](entity_id=entity_id, metric="revenue", period="2023")

    etl.run_etl("600519.SH", entity_id, years=[2023])
    second_rev = tools["fact_get"](entity_id=entity_id, metric="revenue", period="2023")

    assert first_rev["value"] == second_rev["value"]
    # 仍是单条 fact
    from investigation_graph.db import db_connection
    with db_connection() as db:
        cnt = db.execute(
            "SELECT COUNT(*) as c FROM facts WHERE entity_id=? AND metric='revenue' AND period='2023'",
            (entity_id,),
        ).fetchone()
    assert cnt["c"] == 1


def test_run_etl_unknown_stock(etl, tools, fresh_case_with_session):
    node = tools["node_create"](type="company_listed", name="X")
    result = etl.run_etl("999999.SH", node["node_id"], years=[2023])
    # 三表都应识别 0 行（stock_code 不存在）
    for stmt in ("income", "balance", "cashflow"):
        stats = result["statements"][stmt]
        assert isinstance(stats, list)
        assert all(s["rows"] == 0 for s in stats)
