"""分析流水线：读取 → 清洗 → 规则 → 指标 → 输出。"""

from __future__ import annotations

import uuid
from datetime import datetime

from .aggregation import build_indicators
from .cleaning import (
    build_supplier_code_map,
    clean_project_ledger_records,
    clean_small_purchase_records,
)
from .config import AppConfig
from .models import AnalysisResult, DataQualityDetail, DataQualityIssue, RunMeta
from .rules.engine import RuleEngine
from .sinks.base import AlertSink
from .sources.base import DataSource


def analyze(config: AppConfig, source: DataSource) -> AnalysisResult:
    """执行完整分析，不写输出。"""

    started_at = datetime.now()
    run_id = f"{started_at:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    meta = RunMeta(
        run_id=run_id,
        started_at=started_at,
        config_snapshot=config.raw,
    )

    ledger_result = source.load_project_ledger()
    small_result = source.load_small_purchases()
    meta.source_files = {
        "project_ledger": ledger_result.source_file,
        "small_purchase": small_result.source_file,
    }
    meta.total_rows = {
        "project_ledger": ledger_result.total_rows,
        "small_purchase": small_result.total_rows,
    }

    quality_details: list[DataQualityDetail] = []
    deduped_ledger, effective_ledger, ledger_clean_issues = clean_project_ledger_records(
        ledger_result.records, config.should_tender, details_out=quality_details
    )
    full_supplier_code_map = build_supplier_code_map(small_result.records)
    valid_small, small_issues = clean_small_purchase_records(
        small_result.records, config.fragmented, details_out=quality_details
    )

    engine = RuleEngine(config)
    rule_result = engine.analyze(
        deduped_ledger,
        valid_small,
        supplier_code_map=full_supplier_code_map,
        project_deduplicated=True,
        details_out=quality_details,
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

    return AnalysisResult(
        run=meta,
        alerts=rule_result.alerts,
        indicators=indicators,
        quality=quality,
        quality_details=quality_details,
        groups=rule_result.groups,
        name_samples=name_samples,
    )


def run_analysis(
    config: AppConfig, source: DataSource, sink: AlertSink
) -> AnalysisResult:
    """执行分析并写入输出端。"""

    result = analyze(config, source)
    sink.write(result)
    return result
