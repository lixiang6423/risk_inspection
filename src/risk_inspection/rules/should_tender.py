"""应招未招规则。"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from ..cleaning import (
    QualityCollector,
    _record_quality_ctx,
    dedupe_project_records,
    to_wan,
)
from ..config import ShouldTenderConfig
from ..models import DataQualityDetail, DataQualityIssue, ProjectRecord, RiskAlert


def analyze_should_tender(
    records: list[ProjectRecord],
    config: ShouldTenderConfig,
    source: str = "项目台账",
    deduplicate: bool = True,
    details_out: list[DataQualityDetail] | None = None,
) -> tuple[list[RiskAlert], list[DataQualityIssue]]:
    quality = QualityCollector(source)
    alerts: list[RiskAlert] = []
    deduped = dedupe_project_records(records, quality) if deduplicate else list(records)
    parent_groups: dict[tuple[str, str, str], list[ProjectRecord]] = defaultdict(list)
    direct_alerted: set[int] = set()

    for record in deduped:
        display_id = record.project_id or f"ROW-{record.row_number}"
        ctx = _record_quality_ctx(record)
        if not record.project_name:
            quality.add("项目名称为空", display_id, issue_type="数据异常", **ctx)
            continue
        if not record.category:
            quality.add("项目类别为空", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.category not in config.thresholds:
            quality.add(
                "项目类别不在统计范围",
                f"{record.project_name}（{record.category}）",
                detail=f"项目类别={record.category}",
                issue_type="规则排除",
                **ctx,
            )
            continue
        if not record.status:
            quality.add("项目状态为空", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.status not in config.statuses:
            quality.add(
                "项目状态不符合",
                f"{record.project_name}（{record.status}）",
                detail=f"项目状态={record.status}",
                issue_type="规则排除",
                **ctx,
            )
            continue
        if not record.procurement_method:
            quality.add("采购方式为空", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.procurement_method in config.exclude_methods:
            quality.add(
                f"采购方式排除：{record.procurement_method}",
                record.project_name,
                issue_type="规则排除",
                **ctx,
            )
            continue
        if record.procurement_method not in config.methods:
            quality.add(
                "采购方式不符合",
                f"{record.project_name}（{record.procurement_method}）",
                detail=f"采购方式={record.procurement_method}",
                issue_type="规则排除",
                **ctx,
            )
            continue
        if record.budget_amount is None:
            quality.add("概算金额为空", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.announcement_time is None:
            quality.add("中标公告时间为空", record.project_name, issue_type="数据异常", **ctx)
            continue

        unit = record.unit
        if not unit:
            quality.add("项目单位为空", record.project_name, issue_type="数据异常", **ctx)
            unit = "未知单位"

        threshold = config.thresholds[record.category]
        if record.parent_project_id:
            parent_groups[(unit, record.category, record.parent_project_id)].append(
                record
            )
        if record.budget_amount < threshold:
            continue

        direct_alerted.add(id(record))

        period_key = record.announcement_time.strftime("%Y-%m")
        budget_wan = to_wan(record.budget_amount)
        threshold_wan = to_wan(threshold)
        description = (
            f"{unit}的“{record.project_name}”为{record.category}项目，采购方式为"
            f"{record.procurement_method}，概算金额{budget_wan}万元，达到{threshold_wan}万元"
            f"招标标准但未采用公开招标或邀请招标，项目状态为{record.status}，"
            f"中标公告时间为{record.announcement_time:%Y-%m-%d}。"
        )
        alerts.append(
            RiskAlert(
                alert_key=f"ST:{display_id}:{period_key}",
                alert_type="应招未招",
                rule_code="SHOULD_TENDER",
                sub_rule=record.category,
                period_type="MONTH",
                period_key=period_key,
                business_date=record.announcement_time,
                unit=unit,
                unit_type="项目单位",
                project_id=display_id,
                project_name=record.project_name,
                category=record.category,
                budget_amount=record.budget_amount,
                risk_description=description,
                matched_rules="应招未招",
                evidence={
                    "threshold_yuan": str(threshold),
                    "threshold_wan": str(threshold_wan),
                    "procurement_method": record.procurement_method,
                    "status": record.status,
                    "announcement_time": record.announcement_time.isoformat(sep=" "),
                },
            )
        )

    for (unit, category, parent_id), group in parent_groups.items():
        if len(group) < 2:
            continue
        threshold = config.thresholds[category]
        group_total = sum(
            (item.budget_amount or Decimal(0) for item in group), Decimal(0)
        )
        if group_total < threshold:
            continue
        related_ids = [
            item.project_id or f"ROW-{item.row_number}" for item in group
        ]
        total_wan = to_wan(group_total)
        threshold_wan = to_wan(threshold)
        for item in group:
            if id(item) in direct_alerted:
                continue
            assert item.announcement_time is not None
            assert item.budget_amount is not None
            display_id = item.project_id or f"ROW-{item.row_number}"
            period_key = item.announcement_time.strftime("%Y-%m")
            budget_wan = to_wan(item.budget_amount)
            description = (
                f"{unit}的“{item.project_name}”为{category}项目，采购方式为"
                f"{item.procurement_method}，单项概算金额{budget_wan}万元，"
                f"与同主项目编号（{parent_id}）下其他拆分项目合计{total_wan}万元，"
                f"达到{threshold_wan}万元招标标准但未采用公开招标或邀请招标，"
                f"项目状态为{item.status}，中标公告时间为{item.announcement_time:%Y-%m-%d}。"
            )
            alerts.append(
                RiskAlert(
                    alert_key=f"ST:{display_id}:{period_key}",
                    alert_type="应招未招",
                    rule_code="SHOULD_TENDER",
                    sub_rule=category,
                    period_type="MONTH",
                    period_key=period_key,
                    business_date=item.announcement_time,
                    unit=unit,
                    unit_type="项目单位",
                    project_id=display_id,
                    project_name=item.project_name,
                    category=category,
                    budget_amount=item.budget_amount,
                    risk_description=description,
                    matched_rules="应招未招",
                    related_project_ids=related_ids,
                    evidence={
                        "threshold_yuan": str(threshold),
                        "threshold_wan": str(threshold_wan),
                        "procurement_method": item.procurement_method,
                        "status": item.status,
                        "announcement_time": item.announcement_time.isoformat(sep=" "),
                        "parent_project_id": parent_id,
                        "split_group_total_yuan": str(group_total),
                        "split_project_ids": related_ids,
                    },
                )
            )

    if details_out is not None:
        details_out.extend(quality.details())
    return alerts, quality.issues()
