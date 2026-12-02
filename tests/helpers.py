"""测试辅助函数。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from risk_inspection.models import ProjectRecord, SmallPurchaseRecord


def make_small(
    project_id: str = "P1",
    unit: str = "A供电局",
    name: str = "办公用品采购",
    category: str = "货物",
    budget: str | None = "30000",
    deal: str | None = "20000",
    notice: datetime | None = datetime(2026, 1, 10),
    status: str = "采购完成",
    supplier: str = "供应商甲",
    code: str = "CODE-001",
    result_time: datetime | None = None,
) -> SmallPurchaseRecord:
    return SmallPurchaseRecord(
        unit=unit,
        project_name=name,
        project_id=project_id,
        category=category,
        budget_amount=Decimal(budget) if budget is not None else None,
        supplier_name=supplier,
        supplier_code=code,
        deal_amount=Decimal(deal) if deal is not None else None,
        notice_time=notice,
        status=status,
        result_time=result_time,
    )


def make_project(
    project_id: str = "PRJ1",
    unit: str = "广州供电局",
    name: str = "某货物采购项目",
    category: str = "货物",
    status: str = "中标公告",
    method: str = "公开谈判",
    budget: str = "2000000",
    announcement: datetime | None = datetime(2026, 1, 15),
    parent_project_id: str = "",
) -> ProjectRecord:
    return ProjectRecord(
        unit=unit,
        project_name=name,
        project_id=project_id,
        category=category,
        status=status,
        procurement_method=method,
        budget_amount=Decimal(budget) if budget is not None else None,
        announcement_time=announcement,
        parent_project_id=parent_project_id,
    )


def write_xlsx(
    path: Path,
    headers: list[str],
    rows: list[list[Any]],
    sheet_name: str = "Sheet1",
    header_row: int = 1,
) -> Path:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_name
    for _ in range(header_row - 1):
        worksheet.append([None])
    worksheet.append(headers)
    for row in rows:
        worksheet.append(list(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


SMALL_PURCHASE_HEADERS = [
    "序号",
    "项目名称",
    "申请编号",
    "项目类别",
    "承办单位",
    "承办部门",
    "项目概算金额（元）",
    "报价方式",
    "是否发公告",
    "采购申请审批时间",
    "报价截止时间",
    "结果审批时间",
    "通知书发送时间",
    "成交供应商名称",
    "成交供应商统一社会信用代码",
    "成交金额(元)",
    "成交下浮率（%）",
    "调整原因",
    "项目终止原因",
    "项目状态",
]

PROJECT_LEDGER_HEADERS = [
    "项目单位",
    "项目名称",
    "项目编号",
    "项目类别",
    "项目状态",
    "采购方式",
    "概算金额（元）",
    "中标公告发布时间",
]
