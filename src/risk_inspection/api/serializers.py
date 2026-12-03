"""分析结果 JSON 序列化、汇总统计与内存分页筛选。"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Sequence

from ..cleaning import to_wan
from ..models import (
    AnalysisResult,
    DataQualityDetail,
    DataQualityIssue,
    IndicatorValue,
    RiskAlert,
    RunMeta,
)
from .schemas import ApiError

DEFAULT_SECTIONS = frozenset({"summary", "indicators", "alerts", "groups", "quality"})
ALL_SECTIONS = frozenset(
    {
        "summary",
        "indicators",
        "alerts",
        "groups",
        "quality",
        "quality_details",
        "name_samples",
    }
)


def _num(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value)


def _iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return value.isoformat()


def _to_json_compat(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return _iso(value)
    if isinstance(value, dict):
        return {str(k): _to_json_compat(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_json_compat(item) for item in value]
    return value


def parse_sections(raw: str | None) -> set[str]:
    if not raw or not raw.strip():
        return set(DEFAULT_SECTIONS)
    tokens = {item.strip().lower() for item in raw.split(",") if item.strip()}
    if "all" in tokens:
        return set(ALL_SECTIONS)
    unknown = tokens - ALL_SECTIONS
    if unknown:
        raise ApiError(
            400,
            40001,
            f"未知 sections 参数：{', '.join(sorted(unknown))}；"
            f"可选值：{', '.join(sorted(ALL_SECTIONS))}, all",
        )
    return tokens


def serialize_run(run: RunMeta) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "status": run.status,
        "source_files": dict(run.source_files),
        "total_rows": dict(run.total_rows),
        "valid_rows": dict(run.valid_rows),
        "alert_count": run.alert_count,
        "project_ledger_alert_count": run.project_ledger_alert_count,
        "fragmented_alert_count": run.fragmented_alert_count,
        "error_message": run.error_message,
    }


def serialize_indicator(item: IndicatorValue) -> dict[str, Any]:
    return {
        "indicator_code": item.indicator_code,
        "indicator_name": item.indicator_name,
        "period_type": item.period_type,
        "period_key": item.period_key,
        "unit_name": item.unit,
        "indicator_value": _num(item.value),
        "value_unit": item.value_unit,
        "numerator": _num(item.numerator),
        "denominator": _num(item.denominator),
    }


def serialize_alert(alert: RiskAlert) -> dict[str, Any]:
    return {
        "alert_key": alert.alert_key,
        "alert_type": alert.alert_type,
        "rule_code": alert.rule_code,
        "sub_rule": alert.sub_rule,
        "period_type": alert.period_type,
        "period_key": alert.period_key,
        "business_date": _iso(alert.business_date),
        "unit_name": alert.unit,
        "unit_type": alert.unit_type,
        "project_id": alert.project_id,
        "project_name": alert.project_name,
        "category": alert.category,
        "supplier_name": alert.supplier_name,
        "supplier_code": alert.supplier_code,
        "budget_amount": _num(alert.budget_amount),
        "deal_amount": _num(alert.deal_amount),
        "risk_description": alert.risk_description,
        "matched_rules": alert.matched_rules,
        "group_key": alert.group_key,
        "group_id": alert.group_id,
        "window_start": _iso(alert.window_start),
        "window_end": _iso(alert.window_end),
        "window_total": _num(alert.window_total),
        "window_project_count": alert.window_project_count,
        "related_project_ids": list(alert.related_project_ids),
        "evidence": _to_json_compat(alert.evidence),
        "severity": alert.severity,
        "status": alert.status,
    }


def serialize_group(
    row: dict[str, Any],
    *,
    alert_map: dict[str, RiskAlert] | None = None,
    include_projects: bool = False,
) -> dict[str, Any]:
    rules = list(row.get("rules") or ([row["rule"]] if row.get("rule") else []))
    suppliers = list(
        row.get("suppliers")
        or ([row["supplier_name"]] if row.get("supplier_name") else [])
    )
    categories = list(row.get("categories") or [])
    pids = list(row.get("project_ids", []))
    peak_total = row.get("peak_window_total")
    if peak_total is None:
        peak_total = row.get("total")
    data: dict[str, Any] = {
        "group_id": row.get("group_id", ""),
        "unit_name": row.get("unit", ""),
        "rule": row.get("rule", ""),
        "rules": rules,
        "matched_rules": row.get("matched_rules") or ",".join(rules),
        "categories": categories,
        "group_key": row.get("group_key", ""),
        "item_name": row.get("item_name", ""),
        "supplier_name": row.get("supplier_name", ""),
        "suppliers": suppliers,
        "supplier_count": int(row.get("supplier_count", len(suppliers))),
        "match_method": row.get("match_method", ""),
        "min_similarity": row.get("min_similarity"),
        "date_start": _iso(row.get("date_start") or row.get("window_start")),
        "date_end": _iso(row.get("date_end") or row.get("window_end")),
        "window_start": _iso(row.get("window_start")),
        "window_end": _iso(row.get("window_end")),
        "peak_window_start": _iso(
            row.get("peak_window_start") or row.get("window_start")
        ),
        "peak_window_end": _iso(
            row.get("peak_window_end") or row.get("window_end")
        ),
        "peak_window_total": _num(peak_total),
        "peak_window_count": int(
            row.get("peak_window_count", row.get("project_count", 0))
        ),
        "window_count": int(row.get("window_count", 1)),
        "total": _num(row.get("total")),
        "budget_total": _num(row.get("budget_total")),
        "project_count": int(row.get("project_count", 0)),
        "project_ids": pids,
    }
    if "period_project_count" in row:
        data["period_project_count"] = row["period_project_count"]
    if "period_total" in row:
        data["period_total"] = _num(row["period_total"])
    if include_projects and alert_map is not None:
        proj_items = []
        for pid in pids:
            alert = alert_map.get(pid)
            if alert is None:
                continue
            proj_items.append(
                {
                    "alert_key": alert.alert_key,
                    "project_id": alert.project_id,
                    "project_name": alert.project_name,
                    "category": alert.category,
                    "supplier_name": alert.supplier_name,
                    "deal_amount": _num(alert.deal_amount),
                    "budget_amount": _num(alert.budget_amount),
                    "business_date": _iso(alert.business_date),
                    "period_key": alert.period_key,
                    "sub_rule": alert.sub_rule,
                    "matched_rules": alert.matched_rules,
                    "risk_description": alert.risk_description,
                }
            )
        proj_items.sort(key=lambda p: (p["business_date"] or "", p["project_id"]))
        data["projects"] = proj_items
    return data


def serialize_quality_issue(issue: DataQualityIssue) -> dict[str, Any]:
    return {
        "source_name": issue.source,
        "issue_type": issue.issue_type,
        "reason": issue.reason,
        "issue_count": issue.count,
        "detail": issue.detail,
        "samples": list(issue.samples),
    }


def serialize_quality_detail(detail: DataQualityDetail) -> dict[str, Any]:
    return {
        "source_name": detail.source,
        "row_number": detail.row_number if detail.row_number > 0 else None,
        "project_id": detail.project_id,
        "project_name": detail.project_name,
        "unit_name": detail.unit,
        "status": detail.status,
        "issue_type": detail.issue_type,
        "reason": detail.reason,
        "detail": detail.detail,
    }


def serialize_name_sample(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_id": row.get("project_id", ""),
        "unit_name": row.get("unit", ""),
        "period_key": row.get("period_key", ""),
        "project_name": row.get("project_name", ""),
        "category": row.get("category", ""),
        "extracted_name": row.get("extracted_name", ""),
        "canonical_name": row.get("canonical_name", ""),
        "match_method": row.get("match_method", ""),
        "match_score": row.get("match_score"),
    }


def build_summary(result: AnalysisResult, top_n: int = 10) -> dict[str, Any]:
    should_alerts = [a for a in result.alerts if a.rule_code == "SHOULD_TENDER"]
    frag_alerts = [a for a in result.alerts if a.rule_code == "FRAGMENTED_PURCHASE"]

    should_budget = sum((a.budget_amount or Decimal(0)) for a in should_alerts)
    frag_budget = sum((a.budget_amount or Decimal(0)) for a in frag_alerts)
    frag_deal = sum((a.deal_amount or Decimal(0)) for a in frag_alerts)

    ratio_rows = [
        ind
        for ind in result.indicators
        if ind.indicator_code == "FRAGMENTED_AMOUNT_RATIO"
        and ind.period_type == "MONTH"
        and ind.unit != "合计"
    ]
    if not ratio_rows:
        ratio_rows = [
            ind
            for ind in result.indicators
            if ind.indicator_code == "FRAGMENTED_AMOUNT_RATIO"
            and ind.period_type == "MONTH"
        ]
    ratio_num = sum((ind.numerator or Decimal(0)) for ind in ratio_rows)
    ratio_den = sum((ind.denominator or Decimal(0)) for ind in ratio_rows)
    frag_ratio = (
        float(
            (ratio_num / ratio_den * Decimal(100)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
        if ratio_den > 0
        else 0.0
    )

    by_sub_rule_alerts: dict[str, dict[str, Any]] = {
        rule: {"rule": rule, "alert_count": 0, "group_count": 0, "deal_amount_wan": Decimal(0)}
        for rule in ("R0", "R1", "R2", "R3")
    }
    for alert in frag_alerts:
        rules = [r.strip() for r in (alert.matched_rules or alert.sub_rule).split(",") if r.strip()]
        for rule in rules:
            bucket = by_sub_rule_alerts.setdefault(
                rule, {"rule": rule, "alert_count": 0, "group_count": 0, "deal_amount_wan": Decimal(0)}
            )
            bucket["alert_count"] += 1
            bucket["deal_amount_wan"] += alert.deal_amount or Decimal(0)
    for grp in result.groups:
        grp_rules = grp.get("rules") or ([grp["rule"]] if grp.get("rule") else [])
        for rule in grp_rules:
            if rule in by_sub_rule_alerts:
                by_sub_rule_alerts[rule]["group_count"] += 1

    unit_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "should_tender_count": 0,
            "should_tender_budget": Decimal(0),
            "fragmented_count": 0,
            "fragmented_budget": Decimal(0),
        }
    )
    for alert in should_alerts:
        st = unit_stats[alert.unit]
        st["should_tender_count"] += 1
        st["should_tender_budget"] += alert.budget_amount or Decimal(0)
    for alert in frag_alerts:
        st = unit_stats[alert.unit]
        st["fragmented_count"] += 1
        st["fragmented_budget"] += alert.budget_amount or Decimal(0)

    top_units_list = []
    for unit_name, st in unit_stats.items():
        total_budget = st["should_tender_budget"] + st["fragmented_budget"]
        top_units_list.append(
            {
                "unit_name": unit_name,
                "should_tender_count": st["should_tender_count"],
                "should_tender_amount_wan": float(to_wan(st["should_tender_budget"])),
                "fragmented_count": st["fragmented_count"],
                "fragmented_amount_wan": float(to_wan(st["fragmented_budget"])),
                "total_risk_amount_wan": float(to_wan(total_budget)),
            }
        )
    top_units_list.sort(
        key=lambda item: (-item["total_risk_amount_wan"], item["unit_name"])
    )

    return {
        "kpis": {
            "should_tender_count": len(should_alerts),
            "should_tender_amount_wan": float(to_wan(should_budget)),
            "fragmented_count": len(frag_alerts),
            "fragmented_amount_wan": float(to_wan(frag_budget)),
            "fragmented_deal_amount_wan": float(to_wan(frag_deal)),
            "fragmented_amount_ratio": frag_ratio,
            "group_count": len(result.groups),
            "name_sample_count": len(result.name_samples),
            "quality_issue_total": sum(issue.count for issue in result.quality),
            "quality_detail_count": len(result.quality_details),
        },
        "by_rule": [
            {
                "rule_code": "SHOULD_TENDER",
                "alert_count": len(should_alerts),
                "budget_amount_wan": float(to_wan(should_budget)),
            },
            {
                "rule_code": "FRAGMENTED_PURCHASE",
                "alert_count": len(frag_alerts),
                "budget_amount_wan": float(to_wan(frag_budget)),
                "deal_amount_wan": float(to_wan(frag_deal)),
            },
        ],
        "by_sub_rule": [
            {
                "rule": item["rule"],
                "alert_count": item["alert_count"],
                "group_count": item["group_count"],
                "deal_amount_wan": float(to_wan(item["deal_amount_wan"])),
            }
            for item in by_sub_rule_alerts.values()
        ],
        "top_units": top_units_list[: max(top_n, 1)],
    }


def serialize_result(
    result: AnalysisResult,
    sections: set[str] | None = None,
) -> dict[str, Any]:
    selected = sections if sections is not None else set(DEFAULT_SECTIONS)
    payload: dict[str, Any] = {
        "run": serialize_run(result.run),
    }
    if "summary" in selected:
        payload["summary"] = build_summary(result)
    if "indicators" in selected:
        payload["indicators"] = [
            serialize_indicator(item) for item in result.indicators
        ]
    if "alerts" in selected:
        payload["alerts"] = [serialize_alert(item) for item in result.alerts]
    if "groups" in selected:
        sorted_groups = sorted(
            result.groups,
            key=lambda item: (-item.get("total", 0), item.get("unit", ""), item.get("group_id", "")),
        )
        payload["groups"] = [serialize_group(row) for row in sorted_groups]
    if "quality" in selected:
        payload["quality"] = [
            serialize_quality_issue(issue) for issue in result.quality
        ]
    if "quality_details" in selected:
        payload["quality_details"] = [
            serialize_quality_detail(detail) for detail in result.quality_details
        ]
    if "name_samples" in selected:
        payload["name_samples"] = [
            serialize_name_sample(row) for row in result.name_samples
        ]
    return payload


def paginate(
    items: Sequence[Any], page: int, page_size: int
) -> dict[str, Any]:
    total = len(items)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "items": list(items[start:end]),
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }
