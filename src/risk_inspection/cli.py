"""命令行入口。"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import uuid
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .config import ConfigError, load_config
from .models import AnalysisResult, RunMeta
from .pipeline import analyze
from .sinks import CompositeSink, ExcelReportSink, JsonlAlertSink, SqliteAlertSink
from .sources import DataSourceError, ExcelDataSource

LOGGER = logging.getLogger("risk_inspection")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="risk-inspection",
        description="采购风险巡查规则引擎：应招未招与疑点零星采购分析",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze", help="执行一次风险分析")
    analyze_parser.add_argument("--config", default=None, help="规则配置文件路径")
    analyze_parser.add_argument("--project-ledger", default=None, help="项目台账 xlsx")
    analyze_parser.add_argument("--small-purchase", default=None, help="零星采购明细 xlsx")
    analyze_parser.add_argument("--output-dir", default="output", help="输出目录")
    analyze_parser.add_argument("--excel", default=None, help="Excel 报告路径")
    analyze_parser.add_argument("--jsonl", default=None, help="JSONL 预警路径")
    analyze_parser.add_argument("--sqlite", default=None, help="SQLite 预警库路径")
    analyze_parser.add_argument(
        "--no-sqlite", action="store_true", help="不写 SQLite 示例库"
    )
    analyze_parser.add_argument(
        "--period", default=None, help="只输出指定期间：YYYY 或 YYYY-MM"
    )
    analyze_parser.add_argument("--unit", default=None, help="只输出指定单位")
    return parser


def _filter_result(
    result: AnalysisResult, period: str | None, unit: str | None
) -> AnalysisResult:
    if not period and not unit:
        return result

    alerts = result.alerts
    indicators = result.indicators
    groups = result.groups
    name_samples = result.name_samples

    if period:
        if re.fullmatch(r"\d{4}", period):
            alerts = [alert for alert in alerts if alert.business_date.year == int(period)]
            indicators = [
                indicator
                for indicator in indicators
                if (indicator.period_type == "YEAR" and indicator.period_key == period)
                or (
                    indicator.period_type == "MONTH"
                    and indicator.period_key.startswith(f"{period}-")
                )
            ]
            name_samples = [
                row
                for row in name_samples
                if str(row.get("period_key", "")).startswith(f"{period}-")
            ]
        elif re.fullmatch(r"\d{4}-\d{2}", period):
            month = int(period.split("-")[1])
            if not 1 <= month <= 12:
                raise ValueError("--period 月份必须在 01~12 之间")
            alerts = [
                alert
                for alert in alerts
                if alert.business_date.strftime("%Y-%m") == period
            ]
            indicators = [
                indicator
                for indicator in indicators
                if indicator.period_type == "MONTH" and indicator.period_key == period
            ]
            name_samples = [
                row for row in name_samples if row.get("period_key") == period
            ]
        else:
            raise ValueError("--period 格式应为 YYYY 或 YYYY-MM")

    if unit:
        alerts = [alert for alert in alerts if alert.unit == unit]
        indicators = [indicator for indicator in indicators if indicator.unit == unit]
        name_samples = [row for row in name_samples if row.get("unit") == unit]

    alert_by_id = {
        alert.project_id: alert
        for alert in alerts
        if alert.rule_code == "FRAGMENTED_PURCHASE"
    }
    filtered_groups: list[dict] = []
    for row in groups:
        if unit and row.get("unit") != unit:
            continue
        overlap_ids = [
            pid for pid in row.get("project_ids", []) if pid in alert_by_id
        ]
        if not overlap_ids:
            continue
        updated = dict(row)
        if period:
            updated["period_project_count"] = len(overlap_ids)
            updated["period_total"] = sum(
                (alert_by_id[pid].deal_amount or Decimal(0)) for pid in overlap_ids
            )
        filtered_groups.append(updated)
    groups = filtered_groups

    run = replace(
        result.run,
        alert_count=len(alerts),
        project_ledger_alert_count=sum(
            1 for alert in alerts if alert.rule_code == "SHOULD_TENDER"
        ),
        fragmented_alert_count=sum(
            1 for alert in alerts if alert.rule_code == "FRAGMENTED_PURCHASE"
        ),
    )
    return AnalysisResult(
        run=run,
        alerts=alerts,
        indicators=indicators,
        quality=result.quality,
        quality_details=result.quality_details,
        groups=groups,
        name_samples=name_samples,
    )


def _record_failure(
    sqlite_path: Path | None,
    run_id: str,
    started_at: datetime,
    args: argparse.Namespace,
    exc: Exception,
) -> None:
    if sqlite_path is None:
        return
    try:
        failed_meta = RunMeta(
            run_id=run_id,
            started_at=started_at,
            finished_at=datetime.now(),
            status="FAILED",
            source_files={
                "project_ledger": str(args.project_ledger or ""),
                "small_purchase": str(args.small_purchase or ""),
            },
            error_message=str(exc),
        )
        SqliteAlertSink(sqlite_path).write_failed_run(failed_meta)
    except Exception:  # pragma: no cover - 避免覆盖原始业务错误
        LOGGER.warning("写入失败运行记录到 SQLite 失败", exc_info=True)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not args.project_ledger and not args.small_purchase:
        parser.error("至少提供 --project-ledger 或 --small-purchase 之一")

    started_at = datetime.now()
    fallback_run_id = f"{started_at:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    output_dir = Path(args.output_dir)
    excel_path = Path(args.excel) if args.excel else output_dir / "风险巡查结果.xlsx"
    jsonl_path = Path(args.jsonl) if args.jsonl else output_dir / "alerts.jsonl"
    sqlite_path = None
    if not args.no_sqlite:
        sqlite_path = Path(args.sqlite) if args.sqlite else output_dir / "risk.db"

    try:
        config = load_config(args.config)
        source = ExcelDataSource(
            config,
            project_ledger_path=args.project_ledger,
            small_purchase_path=args.small_purchase,
        )
        result = analyze(config, source)
        result = _filter_result(result, args.period, args.unit)

        sinks = [ExcelReportSink(excel_path), JsonlAlertSink(jsonl_path)]
        if sqlite_path is not None:
            sinks.append(SqliteAlertSink(sqlite_path))
        CompositeSink(sinks).write(result)
    except (ConfigError, DataSourceError, ValueError) as exc:
        _record_failure(sqlite_path, fallback_run_id, started_at, args, exc)
        LOGGER.error("%s", exc)
        return 2
    except Exception as exc:  # pragma: no cover - 兜底，避免调度器拿不到明确错误
        _record_failure(sqlite_path, fallback_run_id, started_at, args, exc)
        LOGGER.exception("分析失败：%s", exc)
        return 1

    print(f"运行完成：{result.run.run_id}")
    print(
        "读取行数：项目台账 "
        f"{result.run.total_rows.get('project_ledger', 0)}，零星采购 "
        f"{result.run.total_rows.get('small_purchase', 0)}"
    )
    print(
        "参与计算：项目台账去重 "
        f"{result.run.valid_rows.get('project_ledger_deduped', result.run.valid_rows.get('project_ledger', 0))}"
        f"（有效已公告 {result.run.valid_rows.get('project_ledger', 0)}），"
        f"零星采购 {result.run.valid_rows.get('small_purchase', 0)}"
    )
    print(
        "预警数量：应招未招 "
        f"{result.run.project_ledger_alert_count} 条，疑点零星采购 "
        f"{result.run.fragmented_alert_count} 条"
    )
    print(f"Excel：{excel_path}")
    print(f"JSONL：{jsonl_path}")
    if sqlite_path is not None:
        print(f"SQLite：{sqlite_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
