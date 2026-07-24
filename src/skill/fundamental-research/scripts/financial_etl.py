"""financial_etl.py —— T1 主线 C 财报搬运脚本（零 LLM）。

按 implementation.md §3.3 契约:
- 输入:股票代码 + entity_id(图谱里的 company_listed 节点)+ 财务数据根目录
- 输出:对每个 (entity_id, metric, period) 调用 MCP 工具层 fact_upsert 写入图谱
- 不做派生、不做异常标注、不写 gap

调用方式（文件路径执行,需要先在活跃案件上下文里）:
    conda run -n invest python \\
        src/skill/fundamental-research/scripts/financial_etl.py \\
        --stock-code 600519.SH \\
        --entity-id <node_id>

或批量:
    conda run -n invest python \\
        src/skill/fundamental-research/scripts/financial_etl.py \\
        --batch stock_list.txt

stock_list.txt 每行格式:{stock_code}\\t{entity_id}（或纯 stock_code,此时跳过该行并告警）。

前置条件:MCP server 已开,session_open 已切换活跃案件。脚本通过 import
investigation_graph 包拿到 fact_upsert 工具层 fn 直接调用。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import pandas as pd

# 让本脚本能在不安装为包的情况下找到 metrics_mapping
sys.path.insert(0, str(Path(__file__).parent))
from metrics_mapping import STATEMENT_MAPS  # noqa: E402

from investigation_graph.db import NoActiveCaseError, get_active_case  # noqa: E402
from investigation_graph.server import mcp  # noqa: E402
from investigation_graph.vocab import validate_against_vocabulary  # noqa: E402


def _get_session_open():
    return mcp._tool_manager._tools["session_open"].fn


DEFAULT_FINANCIAL_ROOT = "/home/luke/projects/investment/data/fundamental"


def _get_fact_upsert():
    """从已注册的 FastMCP 实例中拿出 fact_upsert 工具的底层 fn。"""
    return mcp._tool_manager._tools["fact_upsert"].fn


def _get_fact_get():
    return mcp._tool_manager._tools["fact_get"].fn


def convert_period(report_date: str) -> str:
    """report_date 'YYYYMMDD' → period 标识。

    与 implementation.md §3.5 完全一致:
      20240331 → 2024Q1
      20240630 → 2024H1
      20240930 → 2024Q3
      20241231 → 2024
    """
    if not isinstance(report_date, str) or len(report_date) != 8:
        raise ValueError(f"report_date must be YYYYMMDD string, got: {report_date!r}")
    year, month, day = report_date[:4], report_date[4:6], report_date[6:8]
    md = f"{month}{day}"
    if md == "0331":
        return f"{year}Q1"
    if md == "0630":
        return f"{year}H1"
    if md == "0930":
        return f"{year}Q3"
    if md == "1231":
        return year
    raise ValueError(f"unsupported report_date: {report_date} (only Q1/H1/Q3/year-end supported)")


def convert_announce_date(announce_date: Any) -> str | None:
    """announce_date 'YYYYMMDD' → ISO 'YYYY-MM-DD'。None / NaN / 0 → None。"""
    if announce_date is None or pd.isna(announce_date):
        return None
    s = str(int(announce_date)) if isinstance(announce_date, float) else str(announce_date)
    if len(s) != 8 or s == "0" * 8:
        return None
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _build_source_chain_entry(stmt: str, year: int) -> dict:
    """每条 fact 关联一条 source_chain,标注来源 parquet 文件与可靠性。

    source_reliability='B':财务数据库整体可靠,但 README §六已记录个别股票异常。
    info_credibility='2':同一股票同一字段在多次披露时可能因业绩快报混入而不稳。
    """
    entry = {
        "source_name": f"{stmt}_{year}.parquet",
        "source_type": "financial_db",
        "source_reliability": "B",
        "info_credibility": "2",
        "discovery_agent": "financial_etl.py",
    }
    if stmt == "balance":
        # balance 表是母公司口径,绝对值与公开数据有差异（README §二警告）
        entry["discovery_context"] = (
            "母公司口径,绝对值与公开数据（合并口径）有差异,"
            "同比与比率分析仍可用,净资产绝对值不可直接对比"
        )
    return entry


def _etl_one_statement(
    fact_upsert_fn,
    *,
    stmt: str,
    df: pd.DataFrame,
    entity_id: str,
    year: int,
) -> dict:
    """处理一张报表（income/balance/cashflow）的某一年的所有季度行。"""
    field_map = STATEMENT_MAPS[stmt]
    available_fields = [f for f in field_map if f in df.columns]
    missing_fields = [f for f in field_map if f not in df.columns]

    written = 0
    skipped_nan = 0
    skipped_invalid_period = 0

    for _, row in df.iterrows():
        report_date = row.get("report_date")
        announce_date = row.get("announce_date")
        try:
            period = convert_period(report_date)
        except ValueError:
            skipped_invalid_period += 1
            continue
        as_reported_at = convert_announce_date(announce_date)
        source_chain_entry = _build_source_chain_entry(stmt, year)

        for parquet_field in available_fields:
            value = row.get(parquet_field)
            if value is None or pd.isna(value):
                skipped_nan += 1
                continue
            try:
                value_float = float(value)
            except (TypeError, ValueError):
                skipped_nan += 1
                continue

            fact_upsert_fn(
                entity_id=entity_id,
                metric=field_map[parquet_field],
                period=period,
                value=value_float,
                unit="CNY",
                scale="yuan",
                params={},
                as_reported_at=as_reported_at,
                confidence="high",  # 财务数据库 raw 字段,置信度高
                source_chain_entry=source_chain_entry,
            )
            written += 1

    return {
        "year": year,
        "rows": len(df),
        "written": written,
        "skipped_nan": skipped_nan,
        "skipped_invalid_period": skipped_invalid_period,
        "missing_parquet_fields": missing_fields,
    }


def run_etl(
    stock_code: str,
    entity_id: str,
    financial_data_root: str | Path = DEFAULT_FINANCIAL_ROOT,
    years: list[int] | None = None,
) -> dict:
    """对一只股票跑 ETL。返回各表统计。"""
    # 0. 检查活跃案件已开
    try:
        get_active_case()
    except NoActiveCaseError as exc:
        return {"error": "no_active_db", "detail": str(exc)}

    # 1. 预校验所有 metric 名在词表内（一次性,启动时检查映射表手误）
    invalid_metrics: list[str] = []
    for stmt, field_map in STATEMENT_MAPS.items():
        for parquet_field, metric in field_map.items():
            if not validate_against_vocabulary(metric, "metrics"):
                invalid_metrics.append(f"{stmt}.{parquet_field} → {metric}")
    if invalid_metrics:
        return {
            "error": "invalid_metric_in_mapping",
            "detail": "metrics_mapping.py 中的 metric 名不在 metrics.yaml 词表内",
            "items": invalid_metrics,
        }

    fact_upsert_fn = _get_fact_upsert()
    root = Path(financial_data_root)
    result: dict[str, Any] = {"stock_code": stock_code, "entity_id": entity_id, "statements": {}}

    for stmt in STATEMENT_MAPS:
        # 找出该表所有可用年份文件
        stmt_dir = root / stmt
        if not stmt_dir.exists():
            result["statements"][stmt] = {"error": f"directory not found: {stmt_dir}"}
            continue
        year_files = sorted(stmt_dir.glob(f"{stmt}_*.parquet"))
        if years is not None:
            wanted = set(years)
            year_files = [p for p in year_files if int(p.stem.split("_")[1]) in wanted]
        if not year_files:
            result["statements"][stmt] = {"error": "no matching year files"}
            continue

        stmt_stats = []
        for year_file in year_files:
            year = int(year_file.stem.split("_")[1])
            df = pd.read_parquet(year_file)
            df = df[df["stock_code"] == stock_code]
            if df.empty:
                stmt_stats.append({"year": year, "rows": 0, "written": 0, "note": "stock_code not in this year"})
                continue
            stmt_stats.append(
                _etl_one_statement(
                    fact_upsert_fn,
                    stmt=stmt,
                    df=df.reset_index(drop=True),
                    entity_id=entity_id,
                    year=year,
                )
            )
        result["statements"][stmt] = stmt_stats

    return result


def _parse_years(s: str | None) -> list[int] | None:
    if s is None:
        return None
    out: list[int] = []
    for part in s.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            out.extend(range(int(lo), int(hi) + 1))
        elif part:
            out.append(int(part))
    return out


def _parse_batch_file(path: str) -> list[tuple[str, str]]:
    """每行:{stock_code}\\t{entity_id} 或 {stock_code}。后者跳过并告警。"""
    items: list[tuple[str, str]] = []
    skipped: list[str] = []
    for lineno, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t") if "\t" in line else line.split()
        if len(parts) >= 2:
            items.append((parts[0], parts[1]))
        else:
            skipped.append(f"line {lineno}: {line!r} 缺 entity_id")
    if skipped:
        sys.stderr.write(f"[warn] {len(skipped)} 行因缺 entity_id 被跳过:\n")
        for s in skipped:
            sys.stderr.write(f"  {s}\n")
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="财报 ETL:pandas 搬 parquet → MCP fact_upsert（零 LLM）",
    )
    parser.add_argument("--stock-code", help="单股模式:股票代码,如 600519.SH")
    parser.add_argument("--entity-id", help="单股模式:图谱中 company_listed 节点的 node_id")
    parser.add_argument("--batch", help="批量模式:stock_list.txt 路径,每行 stock_code\\tentity_id")
    parser.add_argument(
        "--case-path",
        help="案件目录（含 case.db）。CLI 直接调用时用,主 agent 已开活跃案件时无需指定",
    )
    parser.add_argument(
        "--financial-data-root",
        default=DEFAULT_FINANCIAL_ROOT,
        help=f"财务数据根目录（默认 {DEFAULT_FINANCIAL_ROOT}）",
    )
    parser.add_argument(
        "--years",
        default=None,
        help="年份过滤,如 2023 或 2020-2024 或 2020,2022,2024",
    )
    args = parser.parse_args(argv)

    if not args.batch and not (args.stock_code and args.entity_id):
        parser.error("必须指定 --stock-code + --entity-id（单股）或 --batch（批量）")
    if args.batch and (args.stock_code or args.entity_id):
        parser.error("--batch 与 --stock-code/--entity-id 互斥")

    # 显式指定 case-path 时,在此进程打开它（否则要求主 agent 已设好 active case）
    if args.case_path:
        opened = _get_session_open()(case_path=args.case_path)
        if "error" in opened:
            sys.stderr.write(f"[error] session_open: {opened['error']}: {opened.get('detail')}\n")
            return 1

    years = _parse_years(args.years)

    if args.batch:
        items = _parse_batch_file(args.batch)
        if not items:
            sys.stderr.write(f"[error] 批量文件 {args.batch} 无有效条目\n")
            return 1
        all_results = []
        for i, (sc, eid) in enumerate(items, 1):
            sys.stderr.write(f"[{i}/{len(items)}] {sc} -> {eid}\n")
            r = run_etl(sc, eid, args.financial_data_root, years)
            all_results.append(r)
            if "error" in r:
                sys.stderr.write(f"  [error] {r['error']}: {r.get('detail')}\n")
        # 摘要打印到 stdout
        for r in all_results:
            if "error" in r:
                continue
            total_written = sum(
                s.get("written", 0)
                for stmt_stats in r.get("statements", {}).values()
                if isinstance(stmt_stats, list)
                for s in stmt_stats
            )
            print(f"{r['stock_code']}\t{r['entity_id']}\twritten={total_written}")
        return 0

    # 单股
    result = run_etl(args.stock_code, args.entity_id, args.financial_data_root, years)
    if "error" in result:
        sys.stderr.write(f"[error] {result['error']}: {result.get('detail')}\n")
        if "items" in result:
            for item in result["items"]:
                sys.stderr.write(f"  {item}\n")
        return 1

    # 打印每表摘要
    for stmt, stats in result["statements"].items():
        if isinstance(stats, dict) and "error" in stats:
            sys.stderr.write(f"[{stmt}] {stats['error']}\n")
            continue
        for s in stats:
            missing = s.get("missing_parquet_fields", [])
            missing_note = f", missing_fields={missing}" if missing else ""
            print(
                f"[{stmt}] year={s['year']} rows={s['rows']} "
                f"written={s['written']} skipped_nan={s['skipped_nan']}"
                f" skipped_invalid_period={s['skipped_invalid_period']}{missing_note}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
