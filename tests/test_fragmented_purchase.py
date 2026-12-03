from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from risk_inspection.aggregation import build_indicators
from risk_inspection.models import DataQualityIssue
from risk_inspection.naming import NameExtractor
from risk_inspection.rules.fragmented_purchase import analyze_fragmented_purchases

from helpers import make_project, make_small


def run_rule(records, config):
    extractor = NameExtractor(config.naming)
    return analyze_fragmented_purchases(records, config.fragmented, extractor)


def test_r1_same_item_sliding_window(config) -> None:
    records = [
        make_small(
            project_id="1",
            name="办公用品采购",
            notice=datetime(2026, 1, 10),
            deal="20000",
            budget="25000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            name="办公用品采购",
            notice=datetime(2026, 4, 10),
            deal="20000",
            budget="25000",
            supplier="供应商乙",
            code="C2",
        ),
        make_small(
            project_id="3",
            name="办公用品采购",
            notice=datetime(2026, 6, 1),
            deal="20000",
            budget="25000",
            supplier="供应商丙",
            code="C3",
        ),
    ]
    alerts, groups, _ = run_rule(records, config)

    assert len(alerts) == 3
    assert all("R1" in alert.matched_rules for alert in alerts)
    assert all(alert.window_total == Decimal("60000") for alert in alerts)
    assert groups[0]["project_count"] == 3


def test_window_end_is_exclusive(config) -> None:
    records = [
        make_small(
            project_id="1",
            notice=datetime(2026, 1, 10),
            deal="20000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            notice=datetime(2026, 4, 10),
            deal="20000",
            supplier="供应商乙",
            code="C2",
        ),
        make_small(
            project_id="3",
            notice=datetime(2026, 7, 10),
            deal="20000",
            supplier="供应商丙",
            code="C3",
        ),
    ]
    alerts, _, _ = run_rule(records, config)
    assert alerts == []

    records[2].notice_time = datetime(2026, 7, 9, 23, 59)
    alerts, _, _ = run_rule(records, config)
    assert len(alerts) == 3


def test_threshold_is_strictly_greater(config) -> None:
    exact = make_small(
        project_id="1",
        name="办公用品采购",
        deal="50000",
        supplier="供应商甲",
        code="C1",
    )
    above = make_small(
        project_id="2",
        name="车辆租赁",
        category="服务",
        deal="50001",
        supplier="供应商乙",
        code="C2",
    )
    alerts, _, _ = run_rule([exact, above], config)
    assert [alert.project_id for alert in alerts] == ["2"]
    assert alerts[0].matched_rules == "R0"
    assert alerts[0].sub_rule == "R0"
    assert "单笔超限风险" in alerts[0].risk_description


def test_r0_and_r1_combined_and_dynamic_threshold(config) -> None:
    custom_fragmented = replace(config.fragmented, threshold=Decimal("30000"))
    extractor = NameExtractor(config.naming)
    records = [
        make_small(
            project_id="1",
            name="办公用品采购",
            notice=datetime(2026, 1, 10),
            deal="35000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            name="办公用品采购",
            notice=datetime(2026, 2, 10),
            deal="10000",
            supplier="供应商乙",
            code="C2",
        ),
    ]
    alerts, _, _ = analyze_fragmented_purchases(records, custom_fragmented, extractor)
    by_id = {alert.project_id: alert for alert in alerts}
    assert by_id["1"].matched_rules == "R0,R1"
    assert by_id["2"].matched_rules == "R1"
    assert "超过3万元阈值" in by_id["2"].risk_description


def test_item_name_priority_and_fallback(config) -> None:
    r1 = make_small(
        project_id="1",
        name="2026年1月第一批零星采购",
        category="货物",
        notice=datetime(2026, 1, 10),
        deal="30000",
        supplier="供应商甲",
        code="C1",
    )
    r1.item_name = "绝缘子"
    r2 = make_small(
        project_id="2",
        name="2026年2月第一批零星采购",
        category="货物",
        notice=datetime(2026, 2, 10),
        deal="30000",
        supplier="供应商乙",
        code="C2",
    )
    r2.item_name = "绝缘子"

    alerts, _, _ = run_rule([r1, r2], config)
    assert len(alerts) == 2
    assert all("R1" in alert.matched_rules for alert in alerts)
    assert all(alert.evidence["name_source"] == "item_name" for alert in alerts)
    assert all(alert.evidence["canonical_name"] == "绝缘子" for alert in alerts)


def test_r2_service_sliding_window(config) -> None:
    records = [
        make_small(
            project_id="1",
            name="房屋租赁",
            category="服务",
            notice=datetime(2026, 1, 10),
            deal="20000",
            supplier="房东甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            name="房屋租赁",
            category="服务",
            notice=datetime(2026, 3, 10),
            deal="20000",
            supplier="房东乙",
            code="C2",
        ),
        make_small(
            project_id="3",
            name="房屋租赁",
            category="服务",
            notice=datetime(2026, 5, 10),
            deal="20000",
            supplier="房东丙",
            code="C3",
        ),
    ]
    alerts, _, _ = run_rule(records, config)
    assert len(alerts) == 3
    assert all("R2" in alert.matched_rules for alert in alerts)


def test_r3_same_supplier_similar_names(config) -> None:
    records = [
        make_small(
            project_id="1",
            name="变压器微水仪",
            notice=datetime(2026, 1, 10),
            deal="30000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            name="变压器介损仪",
            notice=datetime(2026, 2, 10),
            deal="30000",
            supplier="供应商甲",
            code="C1",
        ),
    ]
    alerts, _, _ = run_rule(records, config)
    assert len(alerts) == 2
    assert all(alert.matched_rules == "R3" for alert in alerts)


def test_r1_and_r3_deduplicated(config) -> None:
    records = [
        make_small(
            project_id="1",
            notice=datetime(2026, 1, 10),
            deal="20000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            notice=datetime(2026, 2, 10),
            deal="20000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="3",
            notice=datetime(2026, 3, 10),
            deal="20000",
            supplier="供应商甲",
            code="C1",
        ),
    ]
    alerts, _, _ = run_rule(records, config)
    assert len(alerts) == 3
    assert all(alert.matched_rules == "R1,R3" for alert in alerts)


def test_fragmented_indicators_and_ratio(config) -> None:
    records = [
        make_small(
            project_id="1",
            notice=datetime(2026, 1, 10),
            deal="20000",
            budget="10000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            notice=datetime(2026, 1, 20),
            deal="20000",
            budget="10000",
            supplier="供应商乙",
            code="C2",
        ),
        make_small(
            project_id="3",
            notice=datetime(2026, 1, 25),
            deal="20000",
            budget="10000",
            supplier="供应商丙",
            code="C3",
        ),
        # 未命中的对照项目：不同标的、不同供应商
        make_small(
            project_id="4",
            name="车辆租赁",
            category="服务",
            notice=datetime(2026, 1, 15),
            deal="1000",
            budget="20000",
            supplier="供应商丁",
            code="C4",
        ),
    ]
    alerts, _, _ = run_rule(records, config)
    indicators = build_indicators([], alerts, records)

    def find(code: str):
        return next(
            item
            for item in indicators
            if item.indicator_code == code
            and item.period_type == "MONTH"
            and item.period_key == "2026-01"
            and item.unit == "A供电局"
        )

    assert find("FRAGMENTED_PROJECT_COUNT").value == Decimal("3")
    assert find("FRAGMENTED_AMOUNT_WAN").value == Decimal("3.00")
    assert find("FRAGMENTED_AMOUNT_RATIO").value == Decimal("60.00")


def test_indicators_include_project_ledger_denominator_and_zero_rows(config) -> None:
    records = [
        make_small(
            project_id="1",
            unit="A供电局",
            notice=datetime(2026, 1, 10),
            deal="30000",
            budget="30000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="2",
            unit="A供电局",
            notice=datetime(2026, 1, 20),
            deal="30000",
            budget="30000",
            supplier="供应商乙",
            code="C2",
        ),
        make_small(
            project_id="3",
            unit="B供电局",
            name="车辆租赁",
            category="服务",
            notice=datetime(2026, 1, 15),
            deal="10000",
            budget="10000",
            supplier="供应商丙",
            code="C3",
        ),
    ]
    project_records = [
        make_project(
            project_id="PRJ1",
            unit="A供电局",
            budget="140000",
            method="公开招标",
            announcement=datetime(2026, 1, 25),
        )
    ]
    alerts, _, _ = run_rule(records, config)
    indicators = build_indicators([], alerts, records, project_records)

    def find(code: str, unit: str):
        return next(
            item
            for item in indicators
            if item.indicator_code == code
            and item.period_type == "MONTH"
            and item.period_key == "2026-01"
            and item.unit == unit
        )

    # A供电局分母 = 60000 + 140000 = 200000，占比 = 60000 / 200000 = 30.00%
    assert find("FRAGMENTED_AMOUNT_RATIO", "A供电局").value == Decimal("30.00")
    # B供电局无预警，仍补齐 0 值指标行
    assert find("FRAGMENTED_PROJECT_COUNT", "B供电局").value == Decimal("0")
    assert find("FRAGMENTED_AMOUNT_WAN", "B供电局").value == Decimal("0.00")
    assert find("FRAGMENTED_AMOUNT_RATIO", "B供电局").value == Decimal("0.00")
    # A供电局有项目台账但无应招未招预警，仍补齐 0 值行
    assert find("SHOULD_TENDER_PROJECT_COUNT", "A供电局").value == Decimal("0")


def test_zero_denominator_records_quality_issue(config) -> None:
    records = [
        make_small(
            project_id="Z1",
            unit="A供电局",
            notice=datetime(2026, 1, 10),
            deal="60000",
            budget="60000",
        )
    ]
    alerts, _, _ = run_rule(records, config)
    zero_budget_records = [replace(records[0], budget_amount=Decimal("0"))]
    issues: list[DataQualityIssue] = []
    indicators = build_indicators([], alerts, zero_budget_records, issues_out=issues)
    ratio = next(
        item
        for item in indicators
        if item.indicator_code == "FRAGMENTED_AMOUNT_RATIO"
        and item.period_type == "MONTH"
        and item.unit == "A供电局"
    )
    assert ratio.value == Decimal("0.00")
    assert any(issue.reason == "占比分母为0，占比按0.00%输出" for issue in issues)


def test_day_level_window_boundary_and_generic_exclusion(config) -> None:
    # FIX-12a：跨 6 个月的同一自然日，即使小时更早也不得并入窗口
    day_boundary_records = [
        make_small(
            project_id="DAY1",
            name="办公用品采购",
            notice=datetime(2026, 1, 10, 14, 30, 0),
            deal="30000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="DAY2",
            name="办公用品采购",
            notice=datetime(2026, 7, 10, 8, 0, 0),
            deal="30000",
            supplier="供应商乙",
            code="C2",
        ),
    ]
    alerts, _, _ = run_rule(day_boundary_records, config)
    assert alerts == []

    # FIX-02 / FIX-09：泛化盲批名称不参与 Layer 3 与 R3 聚类
    generic_records = [
        make_small(
            project_id="GEN1",
            name="2025年1月第一批零星采购",
            notice=datetime(2026, 1, 10),
            deal="30000",
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="GEN2",
            name="2025年2月第二批零星采购",
            notice=datetime(2026, 2, 10),
            deal="30000",
            supplier="供应商甲",
            code="C1",
        ),
    ]
    gen_alerts, _, gen_issues = run_rule(generic_records, config)
    assert gen_alerts == []
    assert any(i.reason == "标的名称不明确，按项目名称分组" for i in gen_issues)


def test_group_window_scoped_match_method_and_min_similarity(config) -> None:
    import numpy as np
    from risk_inspection.semantic import SemanticMatcher

    class _WindowVecProvider:
        def embed(self, texts: list[str]) -> np.ndarray:
            # 5D 正交子空间：前两维用于“新闻宣传服务”原型；第 3-4 维用于“设备检修”R3 聚类；第 5 维用于其余原型
            table = {
                "新媒体宣传推广": [0.85, 0.52678269, 0.0, 0.0, 0.0],  # cos with 新闻宣传服务 ≈ 0.85
                "新闻宣传服务": [1.0, 0.0, 0.0, 0.0, 0.0],
                "设备甲检修服务": [0.0, 0.0, 0.85, 0.52678269, 0.0],
                "设备乙检修服务": [0.0, 0.0, 1.0, 0.0, 0.0],  # cos(甲, 乙) = 0.85 (< 0.88 R2阈值, >= 0.60 R3阈值)
                "设备丙检修服务": [0.0, 0.0, 0.65, 0.75993421, 0.0],  # cos(乙, 丙) = 0.65
            }
            rows = []
            for t in texts:
                if t in table:
                    rows.append(table[t])
                elif "宣传" in t:
                    rows.append([1.0, 0.0, 0.0, 0.0, 0.0])
                else:
                    rows.append([0.0, 0.0, 0.0, 0.0, 1.0])
            return np.asarray(rows, dtype=np.float32)

    sem_cfg = replace(
        config.semantic,
        provider="tfidf",
        prototype_threshold_service=0.80,
        cluster_threshold_r3=0.60,
        enable_r3_semantic=True,
    )
    matcher = SemanticMatcher(sem_cfg, provider=_WindowVecProvider())
    extractor = NameExtractor(config.naming)

    records = [
        # R2 窗口 1（2024-09, 2024-11）：仅 exact，不应被 2025-12 的 prototype 污染
        make_small(
            project_id="W1-1",
            unit="韶关供电局",
            name="新闻宣传服务",
            category="服务",
            notice=datetime(2024, 9, 1),
            deal="30000",
            supplier="供应商1",
            code="S1",
        ),
        make_small(
            project_id="W1-2",
            unit="韶关供电局",
            name="新闻宣传服务",
            category="服务",
            notice=datetime(2024, 11, 1),
            deal="30000",
            supplier="供应商2",
            code="S2",
        ),
        # R2 窗口 2（2025-11, 2025-12）：exact + prototype
        make_small(
            project_id="W2-1",
            unit="韶关供电局",
            name="新闻宣传服务",
            category="服务",
            notice=datetime(2025, 11, 1),
            deal="30000",
            supplier="供应商3",
            code="S3",
        ),
        make_small(
            project_id="W2-2",
            unit="韶关供电局",
            name="新媒体宣传推广",
            category="服务",
            notice=datetime(2025, 12, 1),
            deal="30000",
            supplier="供应商4",
            code="S4",
        ),
        # R3 跨窗簇：2024年高相似(0.95) + 2025年低相似(0.70)
        make_small(
            project_id="R3-1",
            unit="东莞供电局",
            name="设备甲检修服务",
            category="服务",
            notice=datetime(2024, 2, 1),
            deal="30000",
            supplier="检修公司",
            code="SX",
        ),
        make_small(
            project_id="R3-2",
            unit="东莞供电局",
            name="设备乙检修服务",
            category="服务",
            notice=datetime(2024, 4, 1),
            deal="30000",
            supplier="检修公司",
            code="SX",
        ),
        make_small(
            project_id="R3-3",
            unit="东莞供电局",
            name="设备丙检修服务",
            category="服务",
            notice=datetime(2025, 1, 1),
            deal="30000",
            supplier="检修公司",
            code="SX",
        ),
    ]

    _, groups, _ = analyze_fragmented_purchases(
        records, config.fragmented, extractor, matcher=matcher
    )
    r2_groups = sorted(
        [g for g in groups if g["rule"] == "R2"],
        key=lambda g: g["window_start"],
    )
    assert len(r2_groups) == 2
    assert r2_groups[0]["match_method"] == "exact"
    assert r2_groups[0]["min_similarity"] == 1.0
    assert r2_groups[1]["match_method"] == "prototype"
    assert r2_groups[1]["min_similarity"] == 0.85

    r3_groups = [g for g in groups if g["rule"] == "R3"]
    assert len(r3_groups) == 1
    assert r3_groups[0]["project_ids"] == ["R3-1", "R3-2"]
    assert r3_groups[0]["min_similarity"] == 0.85


def test_plan_a_groups_merge_overlapping_windows_and_cross_rules_without_duplicates(
    config,
) -> None:
    """方案 A：重叠 6 个月滑窗与跨 R1/R3 命中合并为唯一零星采购组，0 重复且精确回填 group_id。"""

    records = [
        make_small(
            project_id="P1",
            unit="广州供电局",
            name="办公用品采购",
            category="货物",
            budget="25000",
            deal="20000",
            notice=datetime(2025, 1, 10),
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="P2",
            unit="广州供电局",
            name="办公用品采购",
            category="货物",
            budget="25000",
            deal="20000",
            notice=datetime(2025, 3, 10),
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="P3",
            unit="广州供电局",
            name="办公用品采购",
            category="货物",
            budget="25000",
            deal="20000",
            notice=datetime(2025, 6, 10),
            supplier="供应商甲",
            code="C1",
        ),
        make_small(
            project_id="P4",
            unit="广州供电局",
            name="办公用品采购",
            category="货物",
            budget="25000",
            deal="20000",
            notice=datetime(2025, 8, 10),
            supplier="供应商乙",
            code="C2",
        ),
    ]
    alerts, groups, _ = run_rule(records, config)
    assert len(alerts) == 4
    # P1/P2/P3 同命中 R1+R3，且 (P1,P2,P3) 与 (P2,P3,P4) 滑窗重叠 → 合为唯一 1 组
    assert len(groups) == 1
    grp = groups[0]
    assert grp["group_id"] == "GRP-0001"
    assert grp["rules"] == ["R1", "R3"]
    assert grp["matched_rules"] == "R1,R3"
    assert grp["categories"] == ["货物"]
    assert grp["project_ids"] == ["P1", "P2", "P3", "P4"]
    assert grp["project_count"] == 4
    assert grp["total"] == Decimal("80000")
    assert grp["peak_window_total"] == Decimal("60000")
    assert grp["peak_window_count"] == 3
    assert all(a.group_id == "GRP-0001" for a in alerts)
