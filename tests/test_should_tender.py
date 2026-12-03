from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal

from risk_inspection.rules.should_tender import analyze_should_tender

from helpers import make_project


def build_sample_records():
    return [
        make_project(
            project_id="GZ-2026-001",
            unit="广州供电局",
            name="广州供电局2026年办公家具采购项目",
            category="货物",
            status="中标公告",
            method="公开谈判",
            budget="2000000",
            announcement=datetime(2026, 1, 15),
        ),
        make_project(
            project_id="GZ-2026-002",
            unit="广州供电局",
            name="广州供电局2026年生产工器具采购",
            category="货物",
            status="结果通知",
            method="公开询比",
            budget="1999900",
            announcement=datetime(2026, 2, 10),
        ),
        make_project(
            project_id="GZ-2026-003",
            unit="广州供电局",
            name="广州供电局2026年变电站改造工程",
            category="工程",
            status="项目完成",
            method="邀请竞价",
            budget="4000000",
            announcement=datetime(2026, 3, 5),
        ),
        make_project(
            project_id="GZ-2026-004",
            unit="广州供电局",
            name="广州供电局2026年物业管理服务",
            category="服务",
            status="项目资料归集",
            method="邀请谈判",
            budget="1000000",
            announcement=datetime(2026, 4, 20),
        ),
        make_project(
            project_id="GZ-2026-005",
            unit="广州供电局",
            name="广州供电局2026年印刷服务",
            category="服务",
            status="中标公告",
            method="公开竞价",
            budget="999900",
            announcement=datetime(2026, 5, 11),
        ),
        make_project(
            project_id="DG-2026-001",
            unit="东莞供电局",
            name="东莞供电局2026年主变压器直接采购",
            category="货物",
            status="中标公告",
            method="直接采购",
            budget="5000000",
            announcement=datetime(2026, 1, 20),
        ),
        make_project(
            project_id="DG-2026-002",
            unit="东莞供电局",
            name="东莞供电局2026年电缆公开招标",
            category="货物",
            status="中标公告",
            method="公开招标",
            budget="5000000",
            announcement=datetime(2026, 2, 20),
        ),
        make_project(
            project_id="DG-2026-003",
            unit="东莞供电局",
            name="东莞供电局2026年开关柜采购",
            category="货物",
            status="编制申请单",
            method="公开询比",
            budget="5000000",
            announcement=datetime(2026, 3, 20),
        ),
        make_project(
            project_id="FS-2026-001",
            unit="佛山供电局",
            name="佛山供电局2026年配网自动化改造工程",
            category="工程",
            status="中标公告",
            method="邀请询比",
            budget="8000000",
            announcement=datetime(2026, 2, 1),
        ),
        make_project(
            project_id="FS-2025-001",
            unit="佛山供电局",
            name="佛山供电局2025年应急抢修服务",
            category="服务",
            status="中标公告",
            method="公开谈判",
            budget="3000000",
            announcement=datetime(2025, 12, 15),
        ),
        make_project(
            project_id="ZQ-2026-001",
            unit="肇庆供电局",
            name="肇庆供电局2026年通信设备采购",
            category="货物",
            status="中标公告",
            method="单一来源",
            budget="3000000",
            announcement=datetime(2026, 3, 1),
        ),
    ]


def test_should_tender_sample(config) -> None:
    alerts, issues = analyze_should_tender(build_sample_records(), config.should_tender)

    assert len(alerts) == 5
    assert sum(alert.budget_amount for alert in alerts) == Decimal("18000000")
    assert {alert.period_key for alert in alerts} == {
        "2025-12",
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
    }
    units = Counter(alert.unit for alert in alerts)
    assert units["广州供电局"] == 3
    assert units["佛山供电局"] == 2
    reasons = {issue.reason for issue in issues}
    assert "采购方式排除：直接采购" in reasons
    assert "采购方式不符合" in reasons
    assert "项目状态不符合" in reasons


def test_threshold_boundary(config) -> None:
    exact = make_project(
        project_id="EXACT",
        category="货物",
        budget="2000000",
        method="公开询比",
        status="中标公告",
    )
    below = make_project(
        project_id="BELOW",
        category="货物",
        budget="1999999.99",
        method="公开询比",
        status="中标公告",
    )
    alerts, _ = analyze_should_tender([exact, below], config.should_tender)
    assert [alert.project_id for alert in alerts] == ["EXACT"]


def test_missing_fields_are_reported(config) -> None:
    records = [
        make_project(project_id="NO-DATE", announcement=None),
        make_project(project_id="NO-AMOUNT", budget=None),
        make_project(project_id="NO-UNIT", unit=""),
    ]
    alerts, issues = analyze_should_tender(records, config.should_tender)
    assert len(alerts) == 1
    assert alerts[0].unit == "未知单位"
    reasons = {issue.reason for issue in issues}
    assert "中标公告时间为空" in reasons
    assert "概算金额为空" in reasons
    assert "项目单位为空" in reasons


def test_should_tender_dedupe_and_issue_types(config) -> None:
    records = [
        make_project(project_id="DUP", budget="2000000", announcement=datetime(2026, 1, 1)),
        make_project(project_id="DUP", budget="3000000", announcement=datetime(2026, 2, 1)),
        make_project(project_id="PUB", method="公开招标", budget="5000000"),
        make_project(project_id="NULLAMT", budget=None),
    ]
    alerts, issues = analyze_should_tender(records, config.should_tender)
    assert len(alerts) == 1
    assert alerts[0].budget_amount == Decimal("3000000")

    by_reason = {issue.reason: issue.issue_type for issue in issues}
    assert by_reason["项目编号重复（已保留最新/最大概算记录）"] == "数据异常"
    assert by_reason["采购方式不符合"] == "规则排除"
    assert by_reason["概算金额为空"] == "数据异常"


def test_should_tender_deduplicate_false_and_parent_project_rollup(config) -> None:
    # deduplicate=False 不重复记录去重质量问题
    dup_records = [
        make_project(project_id="DUP", budget="2000000"),
        make_project(project_id="DUP", budget="2000000"),
    ]
    alerts_no_dedupe, issues_no_dedupe = analyze_should_tender(
        dup_records, config.should_tender, deduplicate=False
    )
    assert len(alerts_no_dedupe) == 2
    assert not any("项目编号重复" in issue.reason for issue in issues_no_dedupe)

    # parent_project_id 拆分合并达到招标门槛（Art. 11(4)）
    split_records = [
        make_project(
            project_id="SUB-1",
            unit="广州供电局",
            name="某变电站修缮一标段",
            category="工程",
            method="公开询比",
            budget="2500000",
            parent_project_id="MAIN-001",
        ),
        make_project(
            project_id="SUB-2",
            unit="广州供电局",
            name="某变电站修缮二标段",
            category="工程",
            method="公开询比",
            budget="2000000",
            parent_project_id="MAIN-001",
        ),
        make_project(
            project_id="SUB-SINGLE",
            unit="广州供电局",
            name="未超标独立工程",
            category="工程",
            method="公开询比",
            budget="2000000",
            parent_project_id="",
        ),
    ]
    split_alerts, _ = analyze_should_tender(
        split_records, config.should_tender, deduplicate=False
    )
    assert {alert.project_id for alert in split_alerts} == {"SUB-1", "SUB-2"}
    assert all(alert.evidence["parent_project_id"] == "MAIN-001" for alert in split_alerts)
    assert all("MAIN-001" in alert.risk_description for alert in split_alerts)


def test_parent_project_rollup_mixed_above_and_below_threshold(config) -> None:
    # Case A: 120万(>=100万) + 30万(<100万) 同主项目编号 -> 2条预警，P-A不重复，P-B按拆单预警
    case_a = [
        make_project(
            project_id="P-A",
            unit="广州供电局",
            name="主项目一标段",
            category="服务",
            method="公开询比",
            budget="1200000",
            parent_project_id="PARENT-1",
        ),
        make_project(
            project_id="P-B",
            unit="广州供电局",
            name="主项目二标段",
            category="服务",
            method="公开询比",
            budget="300000",
            parent_project_id="PARENT-1",
        ),
    ]
    alerts_a, _ = analyze_should_tender(case_a, config.should_tender)
    assert [a.project_id for a in alerts_a] == ["P-A", "P-B"]
    assert alerts_a[1].evidence["parent_project_id"] == "PARENT-1"
    assert alerts_a[1].evidence["split_group_total_yuan"] == "1500000"
    assert alerts_a[1].related_project_ids == ["P-A", "P-B"]

    # Case B: 120万 + 30万 + 40万 -> 3条预警（两个<阈值标段合计仅70万，仍因主项目合计190万而触发）
    case_b = [
        make_project(
            project_id="Q-A",
            unit="广州供电局",
            name="主项目二期一标段",
            category="服务",
            method="公开询比",
            budget="1200000",
            parent_project_id="PARENT-2",
        ),
        make_project(
            project_id="Q-B",
            unit="广州供电局",
            name="主项目二期二标段",
            category="服务",
            method="公开询比",
            budget="300000",
            parent_project_id="PARENT-2",
        ),
        make_project(
            project_id="Q-C",
            unit="广州供电局",
            name="主项目二期三标段",
            category="服务",
            method="公开询比",
            budget="400000",
            parent_project_id="PARENT-2",
        ),
    ]
    alerts_b, _ = analyze_should_tender(case_b, config.should_tender)
    assert [a.project_id for a in alerts_b] == ["Q-A", "Q-B", "Q-C"]
    assert alerts_b[1].evidence["split_group_total_yuan"] == "1900000"
    assert alerts_b[2].evidence["split_group_total_yuan"] == "1900000"
