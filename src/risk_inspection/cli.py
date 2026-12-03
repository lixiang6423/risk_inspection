"""命令行入口。"""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path

from .config import ConfigError, load_config
from .models import RunMeta
from .pipeline import analyze, filter_result
from .sinks import CompositeSink, ExcelReportSink, JsonlAlertSink, SqliteAlertSink
from .sources import DataSourceError, ExcelDataSource

LOGGER = logging.getLogger("risk_inspection")
_filter_result = filter_result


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

    serve_parser = subparsers.add_parser("serve", help="启动 HTTP API 计算组件服务")
    serve_parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    serve_parser.add_argument("--port", type=int, default=8000, help="监听端口，默认 8000")
    serve_parser.add_argument("--config", default=None, help="规则配置文件路径")
    serve_parser.add_argument(
        "--upload-dir",
        default="output/uploads",
        help="上传 Excel 临时槽位目录，默认 output/uploads",
    )
    serve_parser.add_argument(
        "--ttl",
        type=int,
        default=1800,
        help="异步结果在内存中保留的秒数，默认 1800",
    )
    serve_parser.add_argument(
        "--max-workers", type=int, default=2, help="后台计算线程池大小，默认 2"
    )
    serve_parser.add_argument(
        "--max-cached-tasks",
        type=int,
        default=20,
        help="内存中最多保留的终态任务数，默认 20",
    )
    serve_parser.add_argument(
        "--reload", action="store_true", help="开发模式热重载（仅使用默认参数）"
    )
    return parser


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


def _run_serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
        from .api import create_app
    except ImportError as exc:  # pragma: no cover
        LOGGER.error(
            "启动 HTTP 服务缺少依赖，请安装 api 可选依赖：python -m pip install -e \".[api]\"（%s）",
            exc,
        )
        return 2

    if args.reload:
        uvicorn.run(
            "risk_inspection.api:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
        )
        return 0

    app = create_app(
        config_path=args.config,
        upload_dir=args.upload_dir,
        max_workers=args.max_workers,
        ttl_seconds=args.ttl,
        max_cached_tasks=args.max_cached_tasks,
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.command == "serve":
        return _run_serve(args)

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
