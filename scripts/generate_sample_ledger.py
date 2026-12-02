"""生成应招未招样例项目台账。

真实项目台账到位后，只需按同样的列名或修改 config/rules.json 的列映射即可。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "sample" / "项目台账_样例.xlsx"

HEADERS = [
    "项目单位",
    "项目名称",
    "项目编号",
    "项目类别",
    "项目状态",
    "采购方式",
    "概算金额（元）",
    "中标公告发布时间",
]

ROWS = [
    # 命中：货物 200 万边界
    ["广州供电局", "广州供电局2026年办公家具采购项目", "GZ-2026-001", "货物", "中标公告", "公开谈判", 2_000_000, datetime(2026, 1, 15)],
    # 不命中：货物低于 200 万
    ["广州供电局", "广州供电局2026年生产工器具采购", "GZ-2026-002", "货物", "结果通知", "公开询比", 1_999_900, datetime(2026, 2, 10)],
    # 命中：工程 400 万边界
    ["广州供电局", "广州供电局2026年变电站改造工程", "GZ-2026-003", "工程", "项目完成", "邀请竞价", 4_000_000, datetime(2026, 3, 5)],
    # 命中：服务 100 万边界
    ["广州供电局", "广州供电局2026年物业管理服务", "GZ-2026-004", "服务", "项目资料归集", "邀请谈判", 1_000_000, datetime(2026, 4, 20)],
    # 不命中：服务低于 100 万
    ["广州供电局", "广州供电局2026年印刷服务", "GZ-2026-005", "服务", "中标公告", "公开竞价", 999_900, datetime(2026, 5, 11)],
    # 不命中：直接采购
    ["东莞供电局", "东莞供电局2026年主变压器直接采购", "DG-2026-001", "货物", "中标公告", "直接采购", 5_000_000, datetime(2026, 1, 20)],
    # 不命中：公开招标
    ["东莞供电局", "东莞供电局2026年电缆公开招标", "DG-2026-002", "货物", "中标公告", "公开招标", 5_000_000, datetime(2026, 2, 20)],
    # 不命中：状态不符
    ["东莞供电局", "东莞供电局2026年开关柜采购", "DG-2026-003", "货物", "编制申请单", "公开询比", 5_000_000, datetime(2026, 3, 20)],
    # 命中：工程 800 万
    ["佛山供电局", "佛山供电局2026年配网自动化改造工程", "FS-2026-001", "工程", "中标公告", "邀请询比", 8_000_000, datetime(2026, 2, 1)],
    # 命中：跨年服务 300 万
    ["佛山供电局", "佛山供电局2025年应急抢修服务", "FS-2025-001", "服务", "中标公告", "公开谈判", 3_000_000, datetime(2025, 12, 15)],
    # 不命中：单一来源
    ["肇庆供电局", "肇庆供电局2026年通信设备采购", "ZQ-2026-001", "货物", "中标公告", "单一来源", 3_000_000, datetime(2026, 3, 1)],
]


def build() -> Path:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "项目台账"
    worksheet.append(HEADERS)
    for cell in worksheet[1]:
        cell.fill = PatternFill("solid", fgColor="305496")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in ROWS:
        worksheet.append(row)
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = f"A1:H{worksheet.max_row}"
    widths = [18, 42, 16, 10, 12, 14, 16, 22]
    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[worksheet.cell(row=1, column=index).column_letter].width = width
    for row in worksheet.iter_rows(min_row=2, min_col=8, max_col=8):
        for cell in row:
            cell.number_format = "yyyy-mm-dd"

    notes = workbook.create_sheet("说明")
    notes.append(["案例", "预期结果"])
    notes.append(["GZ-2026-001 货物 200 万", "命中（≥200 万）"])
    notes.append(["GZ-2026-002 货物 199.99 万", "不命中"])
    notes.append(["GZ-2026-003 工程 400 万", "命中（≥400 万）"])
    notes.append(["GZ-2026-004 服务 100 万", "命中（≥100 万）"])
    notes.append(["GZ-2026-005 服务 99.99 万", "不命中"])
    notes.append(["DG-2026-001 直接采购", "不命中"])
    notes.append(["DG-2026-002 公开招标", "不命中"])
    notes.append(["DG-2026-003 编制申请单", "不命中"])
    notes.append(["FS-2026-001 工程 800 万", "命中"])
    notes.append(["FS-2025-001 服务 300 万", "命中（跨年）"])
    notes.append(["ZQ-2026-001 单一来源", "不命中"])
    notes.append(["合计", "5 个项目，1800 万元"])

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    path = build()
    print(f"已生成：{path}")
