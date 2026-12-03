"""计算结果获取与内存流式文件导出路由。"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse

from ...pipeline import filter_result
from ...sinks import iter_jsonl_lines, render_excel_bytes
from ..config_utils import validate_period
from ..schemas import ApiError, ApiResponse
from ..serializers import (
    paginate,
    parse_sections,
    serialize_alert,
    serialize_group,
    serialize_indicator,
    serialize_name_sample,
    serialize_quality_detail,
    serialize_quality_issue,
    serialize_result,
)

router = APIRouter(prefix="/api/v1/tasks", tags=["results"])


def _get_filtered_result(
    request: Request,
    task_id: str,
    period: str | None = None,
    unit: str | None = None,
):
    clean_period = validate_period(period)
    clean_unit = unit.strip() if unit and unit.strip() else None
    record, result = request.app.state.task_manager.get_completed_result(task_id)
    if clean_period or clean_unit:
        try:
            result = filter_result(result, clean_period, clean_unit)
        except ValueError as exc:
            raise ApiError(400, 40001, str(exc)) from exc
    return record, result


@router.get("/{task_id}/result", response_model=ApiResponse, summary="一次性拉取完整或裁剪后的分析结果")
def get_task_result(
    task_id: str,
    request: Request,
    sections: str | None = Query(
        default=None,
        description="逗号分隔：summary,indicators,alerts,groups,quality,quality_details,name_samples 或 all",
    ),
    period: str | None = Query(default=None, description="筛选期间：YYYY 或 YYYY-MM"),
    unit: str | None = Query(default=None, description="筛选单位名称"),
) -> ApiResponse:
    selected = parse_sections(sections)
    _, result = _get_filtered_result(request, task_id, period=period, unit=unit)
    return ApiResponse(data=serialize_result(result, sections=selected))


@router.get("/{task_id}/indicators", response_model=ApiResponse, summary="分页获取 5 项核心指标")
def get_task_indicators(
    task_id: str,
    request: Request,
    indicator_code: str | None = Query(default=None),
    period_type: str | None = Query(default=None, description="MONTH 或 YEAR"),
    period_key: str | None = Query(default=None),
    unit: str | None = Query(default=None),
    include_total: bool = Query(default=True, description="是否包含单位为“合计”的汇总行"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
) -> ApiResponse:
    _, result = _get_filtered_result(request, task_id)
    if period_type and period_type.upper() not in {"MONTH", "YEAR"}:
        raise ApiError(400, 40001, "period_type 仅支持 MONTH 或 YEAR")

    items = result.indicators
    if indicator_code:
        items = [i for i in items if i.indicator_code == indicator_code]
    if period_type:
        pt = period_type.upper()
        items = [i for i in items if i.period_type == pt]
    if period_key:
        items = [i for i in items if i.period_key == period_key]
    if unit:
        items = [i for i in items if i.unit == unit]
    elif not include_total:
        items = [i for i in items if i.unit != "合计"]

    serialized = [serialize_indicator(i) for i in items]
    return ApiResponse(data=paginate(serialized, page, page_size))


@router.get("/{task_id}/alerts", response_model=ApiResponse, summary="分页获取预警明细")
def get_task_alerts(
    task_id: str,
    request: Request,
    rule_code: str | None = Query(default=None, description="SHOULD_TENDER 或 FRAGMENTED_PURCHASE"),
    sub_rule: str | None = Query(default=None, description="R0/R1/R2/R3 等"),
    unit: str | None = Query(default=None),
    period: str | None = Query(default=None, description="YYYY 或 YYYY-MM"),
    category: str | None = Query(default=None, description="货物/服务/工程"),
    group_id: str | None = Query(default=None, description="所属分组编号 GRP-XXXX"),
    group_key: str | None = Query(default=None),
    supplier: str | None = Query(default=None, description="模糊匹配成交供应商"),
    keyword: str | None = Query(default=None, description="模糊匹配项目编号/名称/风险描述"),
    sort_by: str = Query(
        default="business_date",
        description="business_date | deal_amount | budget_amount | window_total",
    ),
    sort_order: str = Query(default="desc", description="desc | asc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> ApiResponse:
    if sort_by not in {"business_date", "deal_amount", "budget_amount", "window_total"}:
        raise ApiError(400, 40001, f"不支持的 sort_by 字段：{sort_by}")
    if sort_order not in {"desc", "asc"}:
        raise ApiError(400, 40001, "sort_order 仅支持 desc 或 asc")

    _, result = _get_filtered_result(request, task_id, period=period, unit=unit)
    alerts = list(result.alerts)
    if rule_code:
        alerts = [a for a in alerts if a.rule_code == rule_code]
    if sub_rule:
        target = sub_rule.strip().upper()
        alerts = [
            a
            for a in alerts
            if a.sub_rule.upper() == target
            or target in [t.strip().upper() for t in a.matched_rules.split(",") if t.strip()]
        ]
    if category:
        alerts = [a for a in alerts if a.category == category]
    if group_id:
        target_gid = group_id.strip().upper()
        alerts = [a for a in alerts if a.group_id.upper() == target_gid]
    if group_key:
        alerts = [a for a in alerts if a.group_key == group_key]
    if supplier:
        kw = supplier.strip().lower()
        alerts = [a for a in alerts if kw in a.supplier_name.lower()]
    if keyword:
        kw = keyword.strip().lower()
        alerts = [
            a
            for a in alerts
            if kw in a.project_id.lower()
            or kw in a.project_name.lower()
            or kw in a.risk_description.lower()
            or kw in a.supplier_name.lower()
        ]

    def _sort_key(item: Any) -> Any:
        if sort_by == "business_date":
            return item.business_date
        val = getattr(item, sort_by)
        return val if val is not None else Decimal(-1)

    alerts.sort(key=_sort_key, reverse=(sort_order == "desc"))
    serialized = [serialize_alert(a) for a in alerts]
    return ApiResponse(data=paginate(serialized, page, page_size))


@router.get("/{task_id}/groups", response_model=ApiResponse, summary="分页获取疑点零星采购分组")
def get_task_groups(
    task_id: str,
    request: Request,
    unit: str | None = Query(default=None),
    category: str | None = Query(default=None, description="货物/服务/工程"),
    rule: str | None = Query(default=None, description="R0/R1/R2/R3"),
    match_method: str | None = Query(default=None, description="exact/prototype/vector_cluster/raw"),
    min_total: float | None = Query(default=None, ge=0),
    period: str | None = Query(default=None, description="YYYY 或 YYYY-MM"),
    keyword: str | None = Query(default=None, description="匹配分组编号/主题/供应商/group_key"),
    include_projects: bool = Query(default=False, description="是否内嵌组内每笔零星采购明细"),
    sort_by: str = Query(
        default="total",
        description="total | peak_window_total | project_count | window_start",
    ),
    sort_order: str = Query(default="desc", description="desc | asc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> ApiResponse:
    if sort_by not in {"total", "peak_window_total", "project_count", "window_start"}:
        raise ApiError(400, 40001, f"不支持的 sort_by 字段：{sort_by}")
    if sort_order not in {"desc", "asc"}:
        raise ApiError(400, 40001, "sort_order 仅支持 desc 或 asc")

    _, result = _get_filtered_result(request, task_id, period=period, unit=unit)
    groups = list(result.groups)
    if category:
        groups = [
            g for g in groups if category in (g.get("categories") or [])
        ]
    if rule:
        target_rule = rule.strip().upper()
        groups = [
            g
            for g in groups
            if target_rule in [
                str(r).upper()
                for r in (g.get("rules") or ([g["rule"]] if g.get("rule") else []))
            ]
        ]
    if match_method:
        groups = [g for g in groups if g.get("match_method") == match_method]
    if min_total is not None:
        threshold = Decimal(str(min_total))
        groups = [g for g in groups if (g.get("total") or Decimal(0)) >= threshold]
    if keyword:
        kw = keyword.strip().lower()
        groups = [
            g
            for g in groups
            if kw in str(g.get("group_id", "")).lower()
            or kw in str(g.get("item_name", "")).lower()
            or kw in str(g.get("supplier_name", "")).lower()
            or any(kw in str(s).lower() for s in (g.get("suppliers") or []))
            or kw in str(g.get("group_key", "")).lower()
        ]

    def _sort_key(item: dict[str, Any]) -> Any:
        if sort_by == "project_count":
            return int(item.get("project_count", 0))
        if sort_by == "window_start":
            return item.get("window_start")
        if sort_by == "peak_window_total":
            val = item.get("peak_window_total")
            return val if val is not None else (item.get("total") or Decimal(0))
        return item.get("total") or Decimal(0)

    groups.sort(key=_sort_key, reverse=(sort_order == "desc"))
    paged = paginate(groups, page, page_size)
    alert_map = (
        {
            a.project_id: a
            for a in result.alerts
            if a.rule_code == "FRAGMENTED_PURCHASE"
        }
        if include_projects
        else None
    )
    paged["items"] = [
        serialize_group(g, alert_map=alert_map, include_projects=include_projects)
        for g in paged["items"]
    ]
    return ApiResponse(data=paged)


@router.get("/{task_id}/quality", response_model=ApiResponse, summary="获取数据质量汇总")
def get_task_quality(
    task_id: str,
    request: Request,
    source_name: str | None = Query(default=None),
    issue_type: str | None = Query(default=None),
    include_details: bool = Query(default=False, description="是否一并返回行级质量明细"),
) -> ApiResponse:
    _, result = _get_filtered_result(request, task_id)
    summary_items = result.quality
    if source_name:
        summary_items = [q for q in summary_items if q.source == source_name]
    if issue_type:
        summary_items = [q for q in summary_items if q.issue_type == issue_type]

    data: dict[str, Any] = {
        "items": [serialize_quality_issue(q) for q in summary_items],
        "total": len(summary_items),
    }
    if include_details:
        details = result.quality_details
        if source_name:
            details = [d for d in details if d.source == source_name]
        if issue_type:
            details = [d for d in details if d.issue_type == issue_type]
        data["details"] = [serialize_quality_detail(d) for d in details]
        data["detail_total"] = len(details)
    return ApiResponse(data=data)


@router.get("/{task_id}/quality/details", response_model=ApiResponse, summary="分页获取数据质量行级明细")
def get_task_quality_details(
    task_id: str,
    request: Request,
    source_name: str | None = Query(default=None),
    issue_type: str | None = Query(default=None),
    reason: str | None = Query(default=None),
    unit: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
) -> ApiResponse:
    _, result = _get_filtered_result(request, task_id)
    details = result.quality_details
    if source_name:
        details = [d for d in details if d.source == source_name]
    if issue_type:
        details = [d for d in details if d.issue_type == issue_type]
    if reason:
        details = [d for d in details if d.reason == reason]
    if unit:
        details = [d for d in details if d.unit == unit]
    if keyword:
        kw = keyword.strip().lower()
        details = [
            d
            for d in details
            if kw in d.project_id.lower()
            or kw in d.project_name.lower()
            or kw in d.detail.lower()
        ]
    serialized = [serialize_quality_detail(d) for d in details]
    return ApiResponse(data=paginate(serialized, page, page_size))


@router.get("/{task_id}/name-samples", response_model=ApiResponse, summary="分页获取名称提取与语义归一审计")
def get_task_name_samples(
    task_id: str,
    request: Request,
    unit: str | None = Query(default=None),
    period: str | None = Query(default=None, description="YYYY 或 YYYY-MM"),
    category: str | None = Query(default=None),
    match_method: str | None = Query(default=None, description="exact/prototype/raw"),
    canonical_name: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
) -> ApiResponse:
    _, result = _get_filtered_result(request, task_id, period=period, unit=unit)
    rows = result.name_samples
    if category:
        rows = [r for r in rows if r.get("category") == category]
    if match_method:
        rows = [r for r in rows if r.get("match_method") == match_method]
    if canonical_name:
        rows = [r for r in rows if r.get("canonical_name") == canonical_name]
    if keyword:
        kw = keyword.strip().lower()
        rows = [
            r
            for r in rows
            if kw in str(r.get("project_id", "")).lower()
            or kw in str(r.get("project_name", "")).lower()
            or kw in str(r.get("extracted_name", "")).lower()
            or kw in str(r.get("canonical_name", "")).lower()
        ]
    serialized = [serialize_name_sample(r) for r in rows]
    return ApiResponse(data=paginate(serialized, page, page_size))


@router.get("/{task_id}/exports/excel", summary="从内存实时渲染并下载 8-Sheet Excel 报告")
def export_excel(
    task_id: str,
    request: Request,
    period: str | None = Query(default=None, description="YYYY 或 YYYY-MM"),
    unit: str | None = Query(default=None),
) -> Response:
    record, result = _get_filtered_result(request, task_id, period=period, unit=unit)
    content = render_excel_bytes(result)
    filename = f"风险巡查结果_{record.task_id}.xlsx"
    encoded_name = quote(filename)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="risk_report_{record.task_id}.xlsx"; '
                f"filename*=UTF-8''{encoded_name}"
            )
        },
    )


@router.get("/{task_id}/exports/jsonl", summary="流式下载 alerts.jsonl")
def export_jsonl(
    task_id: str,
    request: Request,
    period: str | None = Query(default=None, description="YYYY 或 YYYY-MM"),
    unit: str | None = Query(default=None),
    rule_code: str | None = Query(default=None),
) -> StreamingResponse:
    record, result = _get_filtered_result(request, task_id, period=period, unit=unit)

    def _stream() -> Iterator[bytes]:
        for line in iter_jsonl_lines(result, rule_code=rule_code):
            yield line.encode("utf-8")

    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="alerts_{record.task_id}.jsonl"'
        },
    )
