"""year_report_splitter 端到端测试,用 10 份真实样本验证。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# 预期样本分类(基于实测)
FINANCIAL_SAMPLE = "000001_2025_平安银行_2025年年度报告_2026-03-21.txt"
NON_FINANCIAL_FILES = {
    "000008_2024_神州高铁_2024年年度报告_2025-04-19.txt",
    "000065_2025_北方国际_2025年年度报告_2026-03-31.txt",
    "000554_2024_泰山石油_2024年年度报告_2025-04-25.txt",
    "000725_2025_京东方A_2025年年度报告_2026-04-01.txt",
    "000880_2025_潍柴重机_2025年年度报告_2026-03-27.txt",
    "002714_2025_牧原股份_2025年年度报告_2026-03-28.txt",
    "300973_2024_立高食品_2024年年度报告_2025-04-29.txt",
    "836957_2024_汉维科技_2024年年度报告_2025-04-16.txt",
    "870299_2024_灿能电力_2024年年度报告_2025-04-18.txt",
}


# ---------------------------------------------------------------------------
# 文件名解析
# ---------------------------------------------------------------------------


def test_parse_filename_standard(splitter):
    r = splitter.parse_filename("002714_2025_牧原股份_2025年年度报告_2026-03-28.txt")
    assert r == {
        "stock_code": "002714",
        "fiscal_year": 2025,
        "company_name": "牧原股份",
        "filing_date": "2026-03-28",
    }


def test_parse_filename_invalid(splitter):
    assert splitter.parse_filename("bad-name.txt") is None
    assert splitter.parse_filename("002714_2025_缺少字段.txt") is None


# ---------------------------------------------------------------------------
# 金融业识别
# ---------------------------------------------------------------------------


def test_financial_bank_skipped(splitter, year_report_dir):
    f = year_report_dir / FINANCIAL_SAMPLE
    if not f.exists():
        pytest.skip(f"样本缺失: {f}")
    r = splitter.split_year_report(f)
    assert r["skipped"] is True
    assert r["skipped_reason"] == "financial_industry_not_supported"
    assert "吸收存款" in r.get("skipped_detail", "") or "strong_signals" in r.get("skipped_detail", "")


def test_financial_detection_zero_false_positive(splitter, patterns, non_financial_samples):
    """9 份非金融样本前 200 行不命中金融业规则。"""
    for f in non_financial_samples:
        if f.name == FINANCIAL_SAMPLE:
            continue
        head = f.read_text(encoding="utf-8", errors="replace").split("\n")[:200]
        head_text = "\n".join(head)
        is_fin, _ = patterns.is_financial_industry(head_text)
        assert not is_fin, f"{f.name} 被误判为金融业"


# ---------------------------------------------------------------------------
# 非金融样本端到端切分
# ---------------------------------------------------------------------------


EXPECTED_SECTIONS = {
    "company_overview",
    "shareholders",
    "management",
    "business_description",
    "customers_suppliers",
    "related_party",
    "accounting_policies",
    "financial_notes",
    "major_events",
    "audit_report",
    "subsidiaries",
}

# 嵌套章节(必须在财务报告节起点之后命中)
NESTED_SECTIONS = {
    "audit_report",
    "accounting_policies",
    "financial_notes",
    "related_party",
    "subsidiaries",
}


@pytest.mark.parametrize(
    "filename",
    sorted(NON_FINANCIAL_FILES),
    ids=lambda x: x.split("_")[0],
)
def test_non_financial_split_full(
    splitter, year_report_dir, filename, tmp_path
):
    """9 份非金融样本:全部 11 章节命中 + 5 嵌套章节内容非空 + JSON 结构合规。"""
    f = year_report_dir / filename
    if not f.exists():
        pytest.skip(f"样本缺失: {f}")

    result = splitter.split_year_report(f)
    out_path = splitter.write_output(result, tmp_path)
    assert out_path.exists()

    # 顶层字段合规
    assert result["skipped"] is False
    assert result["stock_code"] == filename.split("_")[0]
    assert result["fiscal_year"] == int(filename.split("_")[1])
    assert result["source_file"] == filename

    # 全部 11 章节命中且非空
    assert set(result["sections"].keys()) == EXPECTED_SECTIONS
    assert result["missing_sections"] == []
    for sec, content in result["sections"].items():
        assert content, f"{filename}: 章节 {sec} 内容为空"

    # 5 个嵌套章节内容足够长(> 100 字,排除定位错位)
    for sec in NESTED_SECTIONS:
        content = result["sections"][sec]
        assert len(content) > 100, (
            f"{filename}: 嵌套章节 {sec} 内容过短({len(content)} 字),可能定位错位"
        )

    # 切出的文本不含页眉(允许少量漏网,但不能密集出现)
    for sec, content in result["sections"].items():
        page_header_count = content.count("年年度报告全文")
        assert page_header_count < 3, (
            f"{filename}: 章节 {sec} 仍含 {page_header_count} 处页眉噪声"
        )


# ---------------------------------------------------------------------------
# 单独抽查关键章节定位准确
# ---------------------------------------------------------------------------


def test_audit_report_located_correctly(splitter, year_report_dir):
    """audit_report 章节首行应包含"审计报告"关键字 + 审计意见类型字段。"""
    f = year_report_dir / "002714_2025_牧原股份_2025年年度报告_2026-03-28.txt"
    if not f.exists():
        pytest.skip("牧原样本缺失")
    r = splitter.split_year_report(f)
    ar = r["sections"]["audit_report"]
    assert "审计报告" in ar
    assert "审计意见类型" in ar
    assert "无保留意见" in ar  # 牧原 2025 是标准无保留意见


def test_shareholders_located_correctly(splitter, year_report_dir):
    """shareholders 章节应包含股份变动 / 前十大股东表。"""
    f = year_report_dir / "002714_2025_牧原股份_2025年年度报告_2026-03-28.txt"
    if not f.exists():
        pytest.skip("牧原样本缺失")
    r = splitter.split_year_report(f)
    sh = r["sections"]["shareholders"]
    assert "股份变动" in sh
    # 应包含"前10名"或"前十大"股东表述
    assert "前10名" in sh or "前十名" in sh or "前十大" in sh


def test_idempotent(splitter, year_report_dir):
    """同一文件跑两次结果一致。"""
    f = year_report_dir / "002714_2025_牧原股份_2025年年度报告_2026-03-28.txt"
    if not f.exists():
        pytest.skip("牧原样本缺失")
    r1 = splitter.split_year_report(f)
    r2 = splitter.split_year_report(f)
    assert r1["sections"] == r2["sections"]
    assert r1["missing_sections"] == r2["missing_sections"]
