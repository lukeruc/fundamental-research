"""year_report_splitter.py —— 年报 TXT 章节切分。

输入:从 PDF 提取的年报 TXT(文件名约定 `{stock_code}_{year}_{公司名}_{报告类型}_{披露日期}.txt`)
输出:11 章节切分的 JSON(对齐 data-model.md §9.1)

本期只支持非金融业年报(主板/创业板/北交所/科创板)。金融业(银行/保险/券商)
无标准节结构,本期跳过,后续单独迭代。

调用:
    conda run -n invest python src/tools/year_report_splitter.py \\
        --input <单文件 TXT> \\
        --output-root <输出根目录>

    conda run -n invest python src/tools/year_report_splitter.py \\
        --input-dir <目录> \\
        --output-root <输出根目录>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# 让脚本无需安装为包即可 import section_patterns
sys.path.insert(0, str(Path(__file__).parent))
from section_patterns import (  # noqa: E402
    FINANCIAL_REPORT_SECTION_PATTERN,
    NESTED_SECTIONS,
    NESTED_SECTIONS_ORDER,
    NON_NESTED_SECTIONS,
    SECTION_END_BOUNDARIES,
    is_financial_industry,
)

# ---------------------------------------------------------------------------
# 文件名解析
# ---------------------------------------------------------------------------

FILENAME_RE = re.compile(
    r"^(?P<stock_code>\d{6})"
    r"_(?P<year>\d{4})"
    r"_(?P<company_name>[^_]+?)"
    r"_(?P<report_type>[^_]+?)"
    r"_(?P<filing_date>\d{4}-\d{2}-\d{2})"
    r"\.txt$"
)


def parse_filename(filename: str) -> dict | None:
    """解析文件名为 {stock_code, year, company_name, filing_date}。失败返回 None。"""
    m = FILENAME_RE.match(filename)
    if m is None:
        return None
    return {
        "stock_code": m.group("stock_code"),
        "fiscal_year": int(m.group("year")),
        "company_name": m.group("company_name"),
        "filing_date": m.group("filing_date"),
    }


# ---------------------------------------------------------------------------
# 文本预处理
# ---------------------------------------------------------------------------

PAGE_HEADER_RE = re.compile(r"^.{0,50}年年度报告全文\s*$")
ISOLATED_PAGENO_RE = re.compile(r"^\s*\d{1,4}\s*$")
DOT_TOC_RE = re.compile(r"\.{5,}|…{2,}")


def is_toc_line(line: str) -> bool:
    """目录项特征:含连续 5+ 点号或省略号。"""
    return bool(DOT_TOC_RE.search(line))


def clean_lines(raw_lines: list[str]) -> list[str]:
    """清洗:删页眉 / 删孤立页码行 / 合并连续空行。

    保留 □适用 不适用 checkbox(有语义价值)。
    """
    out: list[str] = []
    prev_blank = False
    for ln in raw_lines:
        # 去 CRLF
        ln = ln.rstrip("\r\n")
        stripped = ln.strip()

        # 删页眉行:"XXX 公司YYYY 年年度报告全文"
        if PAGE_HEADER_RE.match(stripped):
            continue
        # 删孤立页码行
        if ISOLATED_PAGENO_RE.match(stripped):
            continue

        # 合并连续空行
        is_blank = stripped == ""
        if is_blank and prev_blank:
            continue
        out.append(ln)
        prev_blank = is_blank
    return out


# ---------------------------------------------------------------------------
# 章节定位
# ---------------------------------------------------------------------------


def locate_financial_section_start(lines: list[str]) -> int | None:
    """定位"财务报告"节起点行(整行节标题模式)。

    整行匹配 `第N节 财务(会计)报告`,排除正文引用句(如"详见第八节财务报告中...")。
    """
    for i, ln in enumerate(lines):
        if FINANCIAL_REPORT_SECTION_PATTERN.match(ln.strip()):
            return i
    return None


def locate_after(lines: list[str], pattern: re.Pattern, start: int) -> int | None:
    """从 start 行号之后搜索,返回首个匹配行号(跳过目录项)。"""
    for i in range(start, len(lines)):
        if is_toc_line(lines[i]):
            continue
        if pattern.search(lines[i]):
            return i
    return None


def locate_first_outside_toc(lines: list[str], pattern: re.Pattern) -> int | None:
    """全文件搜索首个非目录命中。"""
    return locate_after(lines, pattern, 0)


# ---------------------------------------------------------------------------
# 切分主流程
# ---------------------------------------------------------------------------


def split_year_report(txt_path: Path) -> dict:
    """切分单份年报 TXT,返回 JSON dict。"""
    meta = parse_filename(txt_path.name)
    if meta is None:
        return {
            "skipped": True,
            "skipped_reason": "filename_not_parsed",
            "source_file": txt_path.name,
        }

    raw_text = txt_path.read_text(encoding="utf-8", errors="replace")
    raw_lines = raw_text.split("\n")

    # 金融业识别(前 200 行 + 去页眉页码后的纯文本)
    head_for_check = "\n".join(raw_lines[:200])
    is_fin, fin_reason = is_financial_industry(head_for_check)
    if is_fin:
        return {
            **meta,
            "source_file": txt_path.name,
            "skipped": True,
            "skipped_reason": "financial_industry_not_supported",
            "skipped_detail": fin_reason,
            "sections": {},
            "missing_sections": [],
            "stats": {"original_lines": len(raw_lines), "cleaned_lines": 0},
        }

    cleaned = clean_lines(raw_lines)

    # 6 个非嵌套章节:全文件搜(目录外)
    non_nested_hits: dict[str, int] = {}
    for sec, pat in NON_NESTED_SECTIONS.items():
        h = locate_first_outside_toc(cleaned, pat)
        if h is not None:
            non_nested_hits[sec] = h

    # 财务报告节起点
    fin_start = locate_financial_section_start(cleaned)

    # 5 个嵌套章节:在 fin_start 之后搜
    nested_hits: dict[str, int] = {}
    if fin_start is not None:
        for sec in NESTED_SECTIONS_ORDER:
            pat = NESTED_SECTIONS[sec]
            h = locate_after(cleaned, pat, fin_start)
            if h is not None:
                nested_hits[sec] = h

    # 计算各章节边界(起点 → 下一章节起点 或 文件末尾)
    # 把所有命中按行号排序,形成有序的"切点"列表
    all_hits: dict[str, int] = {**non_nested_hits, **nested_hits}
    ordered_secs = sorted(all_hits.items(), key=lambda x: x[1])

    sections: dict[str, str] = {}
    for idx, (sec, start_line) in enumerate(ordered_secs):
        # 默认边界:下一章节起点
        next_start = ordered_secs[idx + 1][1] if idx + 1 < len(ordered_secs) else len(cleaned)
        # 显式结束边界覆盖(如 audit_report 在"二、财务报表"处结束)
        if sec in SECTION_END_BOUNDARIES:
            boundary_pat = SECTION_END_BOUNDARIES[sec]
            for j in range(start_line + 1, next_start):
                if boundary_pat.match(cleaned[j].strip()):
                    next_start = j
                    break
        chunk = "\n".join(cleaned[start_line:next_start]).strip()
        sections[sec] = chunk

    # 缺失章节
    all_target = set(NON_NESTED_SECTIONS) | set(NESTED_SECTIONS)
    missing = sorted(all_target - set(sections.keys()))

    return {
        **meta,
        "source_file": txt_path.name,
        "skipped": False,
        "skipped_reason": None,
        "sections": sections,
        "missing_sections": missing,
        "stats": {
            "original_lines": len(raw_lines),
            "cleaned_lines": len(cleaned),
            "financial_section_start": fin_start,
        },
    }


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def write_output(result: dict, output_root: Path) -> Path:
    """按 {output_root}/{stock_code}/{year}.json 写出。"""
    if result.get("skipped"):
        # 跳过的也写出来,供主 agent 调 gap_create
        stock = result.get("stock_code", "_unknown")
        year = result.get("fiscal_year", 0)
    else:
        stock = result["stock_code"]
        year = result["fiscal_year"]
    out_dir = output_root / stock
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{year}.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="年报 TXT 章节切分:输入单 TXT,输出 11 章节切分 JSON"
    )
    parser.add_argument("--input", help="单文件 TXT 路径")
    parser.add_argument("--input-dir", help="批量模式:目录下所有 *.txt")
    parser.add_argument(
        "--output-root",
        default="data/fundamental/year-report-split",
        help="输出根目录(默认 data/fundamental/year-report-split)",
    )
    args = parser.parse_args(argv)

    if not args.input and not args.input_dir:
        parser.error("必须指定 --input 或 --input-dir")
    if args.input and args.input_dir:
        parser.error("--input 与 --input-dir 互斥")

    output_root = Path(args.output_root)

    if args.input:
        files = [Path(args.input)]
    else:
        files = sorted(Path(args.input_dir).glob("*.txt"))

    summary = []
    for f in files:
        if not f.exists():
            sys.stderr.write(f"[error] 文件不存在: {f}\n")
            continue
        try:
            result = split_year_report(f)
            out_path = write_output(result, output_root)
            if result.get("skipped"):
                sys.stderr.write(
                    f"[skip] {f.name} → {result['skipped_reason']}"
                    f"({result.get('skipped_detail', '')})\n"
                )
            else:
                hit = len(result["sections"])
                miss = len(result["missing_sections"])
                sys.stderr.write(
                    f"[ok] {f.name} → {out_path} ({hit} 章节命中, {miss} 缺失)\n"
                )
            summary.append({
                "file": f.name,
                "skipped": result.get("skipped", False),
                "reason": result.get("skipped_reason"),
                "sections_hit": len(result.get("sections", {})),
                "missing": result.get("missing_sections", []),
            })
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"[error] {f.name}: {exc}\n")
            summary.append({"file": f.name, "error": str(exc)})

    # 摘要打印到 stdout
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
