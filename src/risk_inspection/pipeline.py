"""分析流水线：读取 → 清洗 → 规则 → 指标 → 输出。"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from .aggregation import build_indicators
from .cleaning import (
    build_supplier_code_map,
    clean_project_ledger_records,
    clean_small_purchase_records,
)
from .config import AppConfig
from .models import (
    AnalysisResult,
    DataQualityDetail,
    DataQualityIssue,
    ProgressCallback,
    RunMeta,
)
from .rules.engine import RuleEngine
from .sinks.base import AlertSink
from .sources.base import DataSource


def _safe_emit(
    on_progress: ProgressCallback | None,
    stage: str,
    progress: int,
    message: str,
    metrics: dict[str, Any] | None = None,
) -> None:
    if on_progress is None:
        return
    try:
        on_progress(stage, progress, message, metrics)
    except Exception:  # pragma: no cover - 回调异常不影响规则计算主流程
        pass


def analyze(
    config: AppConfig,
    source: DataSource,
    *,
    on_progress: ProgressCallback | None = None,
    run_id: str | None = None,
) -> AnalysisResult:
    """执行完整分析，不写输出。"""

    started_at = datetime.now()
    actual_run_id = run_id or f"{started_at:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    meta = RunMeta(
        run_id=actual_run_id,
        started_at=started_at,
        config_snapshot=config.raw,
    )

    _safe_emit(on_progress, "LOADING_EXCEL", 5, "正在读取项目台账", None)
    ledger_result = source.load_project_ledger()
    _safe_emit(
        on_progress,
        "LOADING_EXCEL",
        15,
        f"项目台账读取完成（{ledger_result.total_rows} 行），正在读取零星采购明细",
        {"project_ledger_rows": ledger_result.total_rows},
    )
    small_result = source.load_small_purchases()
    meta.source_files = {
        "project_ledger": ledger_result.source_file,
        "small_purchase": small_result.source_file,
    }
    meta.total_rows = {
        "project_ledger": ledger_result.total_rows,
        "small_purchase": small_result.total_rows,
    }
    _safe_emit(
        on_progress,
        "LOADING_EXCEL",
        25,
        f"台账数据读取完成（项目台账 {ledger_result.total_rows} 行，零星采购 {small_result.total_rows} 行）",
        {
            "project_ledger_rows": ledger_result.total_rows,
            "small_purchase_rows": small_result.total_rows,
        },
    )

    quality_details: list[DataQualityDetail] = []
    deduped_ledger, effective_ledger, ledger_clean_issues = clean_project_ledger_records(
        ledger_result.records, config.should_tender, details_out=quality_details
    )
    full_supplier_code_map = build_supplier_code_map(small_result.records)
    valid_small, small_issues = clean_small_purchase_records(
        small_result.records, config.fragmented, details_out=quality_details
    )
    _safe_emit(
        on_progress,
        "CLEANING",
        35,
        f"数据清洗与去重完成（有效项目台账 {len(effective_ledger)} 条，有效零星采购 {len(valid_small)} 条）",
        {
            "valid_ledger_rows": len(effective_ledger),
            "valid_ledger_deduped": len(deduped_ledger),
            "valid_small_rows": len(valid_small),
        },
    )

    engine = RuleEngine(config)
    wrapped_cb: ProgressCallback | None = (
        (lambda stg, pct, msg, met: _safe_emit(on_progress, stg, pct, msg, met))
        if on_progress is not None
        else None
    )
    rule_result = engine.analyze(
        deduped_ledger,
        valid_small,
        supplier_code_map=full_supplier_code_map,
        project_deduplicated=True,
        details_out=quality_details,
        on_progress=wrapped_cb,
    )

    should_tender_alerts = [
        alert for alert in rule_result.alerts if alert.rule_code == "SHOULD_TENDER"
    ]
    fragmented_alerts = [
        alert
        for alert in rule_result.alerts
        if alert.rule_code == "FRAGMENTED_PURCHASE"
    ]
    indicator_issues: list[DataQualityIssue] = []
    indicators = build_indicators(
        should_tender_alerts,
        fragmented_alerts,
        valid_small,
        effective_ledger,
        issues_out=indicator_issues,
    )

    meta.valid_rows = {
        "project_ledger": len(effective_ledger),
        "project_ledger_deduped": len(deduped_ledger),
        "small_purchase": len(valid_small),
    }
    meta.alert_count = len(rule_result.alerts)
    meta.project_ledger_alert_count = len(should_tender_alerts)
    meta.fragmented_alert_count = len(fragmented_alerts)
    meta.finished_at = datetime.now()
    meta.status = "SUCCESS"

    extra_issues: list[DataQualityIssue] = [*indicator_issues]
    if valid_small and not ledger_result.source_file:
        extra_issues.append(
            DataQualityIssue(
                source="指标汇总",
                reason="未提供项目台账，疑点零星采购占比分母降级为同期有效零星采购概算合计",
                count=1,
                issue_type="规则提示",
            )
        )

    quality = [
        *ledger_result.issues,
        *ledger_clean_issues,
        *small_result.issues,
        *small_issues,
        *rule_result.issues,
        *extra_issues,
    ]
    name_samples = [
        {
            "project_id": record.project_id or f"ROW-{record.row_number}",
            "project_name": record.project_name,
            "category": record.category,
            "extracted_name": record.extracted_name,
            "canonical_name": record.canonical_name,
            "unit": record.unit,
            "period_key": record.notice_time.strftime("%Y-%m"),
            "match_method": record.match_method,
            "match_score": record.match_score,
        }
        for record in valid_small
    ]

    _safe_emit(
        on_progress,
        "AGGREGATING",
        95,
        f"核心指标聚合完成（指标 {len(indicators)} 项，名称样本 {len(name_samples)} 条）",
        {"indicator_count": len(indicators), "name_sample_count": len(name_samples)},
    )

    return AnalysisResult(
        run=meta,
        alerts=rule_result.alerts,
        indicators=indicators,
        quality=quality,
        quality_details=quality_details,
        groups=rule_result.groups,
        name_samples=name_samples,
    )


def filter_result(
    result: AnalysisResult, period: str | None, unit: str | None
) -> AnalysisResult:
    """按期间（YYYY 或 YYYY-MM）与单位联动过滤分析结果。"""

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
    filtered_groups: list[dict[str, Any]] = []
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


def run_analysis(
    config: AppConfig, source: DataSource, sink: AlertSink
) -> AnalysisResult:
    """执行分析并写入输出端。"""

    result = analyze(config, source)
    sink.write(result)
    return result
