"""Excel 报告输出。"""

from __future__ import annotations

import io
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..cleaning import to_wan
from ..models import AnalysisResult
from .base import to_jsonable

_HEADER_FILL = PatternFill("solid", fgColor="305496")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_THIN = Side(style="thin", color="D9E1F2")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _number(value: Decimal | None) -> float | int | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _wan(amount: Decimal | None) -> float | None:
    if amount is None:
        return None
    return float(to_wan(amount))


def _display(value: Any) -> Any:
    if isinstance(value, Decimal):
        return _number(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (list, tuple, set)):
        return "、".join(str(item) for item in value)
    return value


class ExcelReportSink:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    @classmethod
    def build_workbook(cls, result: AnalysisResult) -> Workbook:
        workbook = Workbook()
        workbook.remove(workbook.active)

        cls._write_indicators(workbook, result)
        cls._write_should_tender(workbook, result)
        cls._write_fragmented(workbook, result)
        cls._write_groups(workbook, result)
        cls._write_names(workbook, result)
        cls._write_quality(workbook, result)
        cls._write_quality_detail(workbook, result)
        cls._write_run_info(workbook, result)
        return workbook

    @classmethod
    def render_bytes(cls, result: AnalysisResult) -> bytes:
        workbook = cls.build_workbook(result)
        buffer = io.BytesIO()
        try:
            workbook.save(buffer)
            return buffer.getvalue()
        finally:
            workbook.close()
            buffer.close()

    def write(self, result: AnalysisResult) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        workbook = self.build_workbook(result)
        try:
            workbook.save(self.path)
        finally:
            workbook.close()

    @staticmethod
    def _write_indicators(workbook: Workbook, result: AnalysisResult) -> None:
        headers = [
            "指标代码",
            "指标名称",
            "期间类型",
            "期间",
            "统计单位",
            "指标值",
            "指标单位",
            "分子（元）",
            "分母（元）",
        ]
        rows = [
            [
                item.indicator_code,
                item.indicator_name,
                "月" if item.period_type == "MONTH" else "年",
                item.period_key,
                item.unit,
                item.value,
                item.value_unit,
                item.numerator,
                item.denominator,
            ]
            for item in result.indicators
        ]
        ExcelReportSink._add_sheet(workbook, "指标汇总", headers, rows)

    @staticmethod
    def _write_should_tender(workbook: Workbook, result: AnalysisResult) -> None:
        headers = [
            "预警编号",
            "期间",
            "项目单位",
            "项目编号",
            "项目名称",
            "项目类别",
            "采购方式",
            "项目状态",
            "概算金额（万元）",
            "中标公告时间",
            "风险描述",
        ]
        rows = [
            [
                alert.alert_key,
                alert.period_key,
                alert.unit,
                alert.project_id,
                alert.project_name,
                alert.category,
                alert.evidence.get("procurement_method", ""),
                alert.evidence.get("status", ""),
                _wan(alert.budget_amount),
                alert.business_date,
                alert.risk_description,
            ]
            for alert in result.alerts
            if alert.rule_code == "SHOULD_TENDER"
        ]
        ExcelReportSink._add_sheet(workbook, "应招未招明细", headers, rows)

    @staticmethod
    def _write_fragmented(workbook: Workbook, result: AnalysisResult) -> None:
        headers = [
            "预警编号",
            "所属分组编号",
            "期间",
            "承办单位",
            "申请编号",
            "项目名称",
            "项目类别",
            "标的名称",
            "成交供应商",
            "成交金额（元）",
            "概算金额（元）",
            "通知书发送时间",
            "命中规则",
            "分组合计（元）",
            "窗口开始",
            "窗口结束（不含）",
            "关联项目数",
            "风险描述",
        ]
        rows = [
            [
                alert.alert_key,
                alert.group_id,
                alert.period_key,
                alert.unit,
                alert.project_id,
                alert.project_name,
                alert.category,
                alert.evidence.get("canonical_name", ""),
                alert.supplier_name,
                alert.deal_amount,
                alert.budget_amount,
                alert.business_date,
                alert.matched_rules,
                alert.window_total,
                alert.window_start,
                alert.window_end,
                alert.window_project_count,
                alert.risk_description,
            ]
            for alert in result.alerts
            if alert.rule_code == "FRAGMENTED_PURCHASE"
        ]
        ExcelReportSink._add_sheet(workbook, "疑点明细", headers, rows)

    @staticmethod
    def _write_groups(workbook: Workbook, result: AnalysisResult) -> None:
        has_period_cols = any("period_project_count" in row for row in result.groups)
        headers = [
            "分组编号",
            "承办单位",
            "项目类别",
            "命中规则",
            "零星采购分组主题",
            "涉及供应商",
            "匹配方式",
            "最低相似度",
            "时间跨度开始",
            "时间跨度结束",
            "整组项目数",
            "整组成交合计（元）",
            "整组概算合计（元）",
            "峰值6月窗口开始",
            "峰值6月窗口结束（不含）",
            "峰值窗口金额（元）",
            "峰值窗口笔数",
        ]
        if has_period_cols:
            headers.extend(["本期项目数", "本期成交金额（元）"])
        headers.append("关联申请编号")

        rows = []
        for row in sorted(
            result.groups,
            key=lambda item: (-item.get("total", 0), item.get("unit", ""), item.get("group_id", "")),
        ):
            suppliers = row.get("suppliers") or (
                [row["supplier_name"]] if row.get("supplier_name") else []
            )
            supplier_display = (
                suppliers[0]
                if len(suppliers) == 1
                else (f"{suppliers[0]} 等{len(suppliers)}家" if suppliers else "")
            )
            categories = row.get("categories") or []
            rules_text = row.get("matched_rules") or row.get("rule", "")
            peak_start = row.get("peak_window_start") or row.get("window_start")
            peak_end = row.get("peak_window_end") or row.get("window_end")
            peak_total = row.get("peak_window_total")
            if peak_total is None:
                peak_total = row.get("total")
            peak_count = row.get("peak_window_count") or row.get("project_count")

            line = [
                row.get("group_id", ""),
                row.get("unit", ""),
                "、".join(categories),
                rules_text,
                row.get("item_name", ""),
                supplier_display,
                row.get("match_method", ""),
                row.get("min_similarity"),
                row.get("date_start") or row.get("window_start"),
                row.get("date_end") or row.get("window_end"),
                row.get("project_count"),
                row.get("total"),
                row.get("budget_total"),
                peak_start,
                peak_end,
                peak_total,
                peak_count,
            ]
            if has_period_cols:
                line.extend(
                    [row.get("period_project_count"), row.get("period_total")]
                )
            line.append("、".join(row.get("project_ids", [])))
            rows.append(line)
        ExcelReportSink._add_sheet(workbook, "疑点分组", headers, rows)

    @staticmethod
    def _write_names(workbook: Workbook, result: AnalysisResult) -> None:
        headers = [
            "申请编号",
            "承办单位",
            "期间",
            "项目名称",
            "项目类别",
            "提取名称",
            "归一名称",
            "匹配方式",
            "相似度",
        ]
        rows = [
            [
                row["project_id"],
                row.get("unit", ""),
                row.get("period_key", ""),
                row["project_name"],
                row["category"],
                row["extracted_name"],
                row["canonical_name"],
                row.get("match_method", ""),
                row.get("match_score"),
            ]
            for row in result.name_samples
        ]
        ExcelReportSink._add_sheet(workbook, "名称提取", headers, rows)

    @staticmethod
    def _write_quality(workbook: Workbook, result: AnalysisResult) -> None:
        headers = ["数据源", "问题类别", "问题类型", "数量", "说明", "样例"]
        rows = [
            [
                issue.source,
                issue.issue_type,
                issue.reason,
                issue.count,
                issue.detail,
                "；".join(issue.samples),
            ]
            for issue in result.quality
        ]
        ExcelReportSink._add_sheet(workbook, "数据质量", headers, rows)

    @staticmethod
    def _write_quality_detail(workbook: Workbook, result: AnalysisResult) -> None:
        headers = [
            "数据源",
            "Excel行号",
            "申请/项目编号",
            "项目名称",
            "单位",
            "项目状态",
            "问题类别",
            "问题类型",
            "说明",
        ]
        rows = [
            [
                item.source,
                item.row_number if item.row_number > 0 else None,
                item.project_id,
                item.project_name,
                item.unit,
                item.status,
                item.issue_type,
                item.reason,
                item.detail,
            ]
            for item in result.quality_details
        ]
        ExcelReportSink._add_sheet(workbook, "数据质量明细", headers, rows)

    @staticmethod
    def _write_run_info(workbook: Workbook, result: AnalysisResult) -> None:
        run = result.run
        snapshot_text = json.dumps(
            to_jsonable(run.config_snapshot), ensure_ascii=False, indent=2
        )
        if len(snapshot_text) > 32767:
            snapshot_text = snapshot_text[:32700] + "\n... (truncated)"
        rows = [
            ("运行编号", run.run_id),
            ("开始时间", run.started_at),
            ("结束时间", run.finished_at),
            ("状态", run.status),
            ("数据源", json.dumps(to_jsonable(run.source_files), ensure_ascii=False)),
            ("总行数", json.dumps(to_jsonable(run.total_rows), ensure_ascii=False)),
            ("有效行数", json.dumps(to_jsonable(run.valid_rows), ensure_ascii=False)),
            ("预警总数", run.alert_count),
            ("应招未招预警数", run.project_ledger_alert_count),
            ("疑点零星采购预警数", run.fragmented_alert_count),
            ("配置快照", snapshot_text),
            ("错误信息", run.error_message),
        ]
        worksheet = workbook.create_sheet("运行信息")
        worksheet.sheet_view.showGridLines = False
        for row_index, (key, value) in enumerate(rows, start=1):
            worksheet.cell(row=row_index, column=1, value=key).font = Font(bold=True)
            cell = worksheet.cell(row=row_index, column=2, value=_display(value))
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        worksheet.column_dimensions["A"].width = 24
        worksheet.column_dimensions["B"].width = 90

    @staticmethod
    def _add_sheet(
        workbook: Workbook,
        title: str,
        headers: list[str],
        rows: list[list[Any]],
    ) -> None:
        worksheet = workbook.create_sheet(title)
        worksheet.sheet_view.showGridLines = False
        worksheet.append(headers)
        for cell in worksheet[1]:
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = _BORDER
        worksheet.row_dimensions[1].height = 24

        for row in rows:
            worksheet.append([_display(value) for value in row])

        decimal_cols = {
            idx
            for idx, header in enumerate(headers, start=1)
            if any(token in header for token in ("金额", "合计", "相似度", "分子", "分母"))
        }
        unit_col = headers.index("指标单位") + 1 if "指标单位" in headers else None
        value_col = headers.index("指标值") + 1 if "指标值" in headers else None

        for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row):
            unit_text = row[unit_col - 1].value if unit_col is not None else None
            for col_idx, cell in enumerate(row, start=1):
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = _BORDER
                if isinstance(cell.value, float):
                    cell.number_format = "0.00"
                elif isinstance(cell.value, int) and (
                    col_idx in decimal_cols
                    or (
                        col_idx == value_col
                        and unit_text in {"万元", "%"}
                    )
                ):
                    cell.number_format = "0.00"

        worksheet.freeze_panes = "A2"
        if worksheet.max_row >= 1:
            worksheet.auto_filter.ref = (
                f"A1:{get_column_letter(len(headers))}{worksheet.max_row}"
            )
        ExcelReportSink._autosize(worksheet, headers)

    @staticmethod
    def _autosize(worksheet: Worksheet, headers: list[str]) -> None:
        for column_index, header in enumerate(headers, start=1):
            width = ExcelReportSink._display_width(header)
            for row_index in range(2, min(worksheet.max_row, 200) + 1):
                value = worksheet.cell(row=row_index, column=column_index).value
                width = max(width, ExcelReportSink._display_width(value))
            worksheet.column_dimensions[get_column_letter(column_index)].width = min(
                max(width + 2, 10), 60
            )

    @staticmethod
    def _display_width(value: Any) -> int:
        if value is None:
            return 0
        text = str(value)
        return sum(2 if ord(char) > 127 else 1 for char in text)


def render_excel_bytes(result: AnalysisResult) -> bytes:
    """在内存中渲染 8-Sheet Excel 报告字节流，不写磁盘。"""

    return ExcelReportSink.render_bytes(result)
