from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

from risk_inspection.cleaning import (
    QualityCollector,
    add_months,
    build_supplier_code_map,
    clean_project_ledger_records,
    clean_small_purchase_records,
    normalize_category,
    normalized_supplier_code,
    parse_datetime,
    parse_decimal,
    supplier_key,
)
from risk_inspection.config import ConfigError, config_from_dict
from risk_inspection.models import DataQualityDetail

from helpers import make_project, make_small


def test_parse_decimal() -> None:
    assert parse_decimal("1,234.50元") == Decimal("1234.50")
    assert parse_decimal("4.5万元") == Decimal("45000.0")
    assert parse_decimal("1.5亿元") == Decimal("150000000.0")
    assert parse_decimal("2亿") == Decimal("200000000")
    assert parse_decimal("第2批") is None
    assert parse_decimal("2025年") is None
    assert parse_decimal("--") is None
    assert parse_decimal("") is None
    assert parse_decimal(123) == Decimal("123")


def test_parse_datetime() -> None:
    assert parse_datetime("2024-01-08 08:42:44") == datetime(2024, 1, 8, 8, 42, 44)
    assert parse_datetime("2024/1/8") == datetime(2024, 1, 8)
    assert parse_datetime("2024年1月8日") == datetime(2024, 1, 8)
    assert parse_datetime(45299) == datetime(2024, 1, 8)
    assert parse_datetime("") is None
    assert parse_datetime("2024-01") == datetime(2024, 1, 1)


def test_add_months() -> None:
    assert add_months(datetime(2026, 1, 10), 6) == datetime(2026, 7, 10)
    assert add_months(datetime(2026, 1, 31), 1) == datetime(2026, 2, 28)
    assert add_months(datetime(2025, 12, 15), 6) == datetime(2026, 6, 15)


def test_normalize_category() -> None:
    assert normalize_category("货物类") == "货物"
    assert normalize_category("工程") == "工程"
    assert normalize_category("服务类") == "服务"


def test_clean_small_purchase_records(config) -> None:
    records = [
        make_small(project_id="1", name="办公用品采购"),
        make_small(project_id="2", name="测试"),
        make_small(project_id="3", name="无日期项目", notice=None),
        make_small(project_id="4", name="零金额项目", deal="0"),
        make_small(project_id="5", name="终止项目", status="已终止"),
        make_small(
            project_id="6",
            name="重复项目",
            notice=datetime(2026, 1, 1),
            deal="100",
        ),
        make_small(
            project_id="6",
            name="重复项目",
            notice=datetime(2026, 2, 1),
            deal="200",
        ),
    ]
    valid, issues = clean_small_purchase_records(records, config.fragmented)

    assert len(valid) == 2
    duplicate = [record for record in valid if record.project_id == "6"][0]
    assert duplicate.deal_amount == Decimal("200")
    reasons = {issue.reason for issue in issues}
    assert "测试/无效项目名称" in reasons
    assert "通知书发送时间为空" in reasons
    assert "成交金额低于最低值" in reasons
    assert "项目状态排除：已终止" in reasons
    assert "申请编号重复（已保留最新/最大成交记录）" in reasons


def test_discount_rate_fallback_and_date_fallback(config) -> None:
    discount_ok = make_small(
        project_id="D1",
        name="下浮点有效",
        budget="47000",
        deal=None,
    )
    discount_ok.quote_mode = "下浮点报价"
    discount_ok.discount_rate = Decimal("40")

    discount_bad = make_small(
        project_id="D2",
        name="下浮点越界",
        budget="47000",
        deal=None,
    )
    discount_bad.discount_rate = Decimal("120")

    fallback_date = make_small(
        project_id="D3",
        name="回退审批时间",
        notice=None,
        result_time=datetime(2026, 2, 1),
    )

    published = make_small(
        project_id="D4",
        name="发布公告中",
        notice=None,
        status="发布公告",
    )

    test_upper = make_small(project_id="D5", name="TEST")

    valid, issues = clean_small_purchase_records(
        [discount_ok, discount_bad, fallback_date, published, test_upper],
        config.fragmented,
    )

    assert [item.project_id for item in valid] == ["D1", "D3"]
    assert valid[0].deal_amount == Decimal("28200.00")
    assert valid[1].notice_time == datetime(2026, 2, 1)

    issue_map = {issue.reason: issue.issue_type for issue in issues}
    assert issue_map["下浮点报价按概算与下浮率折算成交金额"] == "数据补全"
    assert issue_map["通知书时间为空，回退结果审批时间"] == "数据补全"
    assert issue_map["项目状态排除：发布公告"] == "规则排除"
    assert issue_map["成交金额为空"] == "数据异常"
    assert issue_map["测试/无效项目名称"] == "数据异常"


def test_dedupe_without_project_id_and_supplier_code_backfill(config) -> None:
    r1 = make_small(
        project_id="",
        name="无编号项目",
        notice=datetime(2026, 1, 10),
        deal="1000",
        supplier="广东某科技有限公司",
        code="91440000MA5111111X",
    )
    r2 = make_small(
        project_id="",
        name="无编号项目",
        notice=datetime(2026, 1, 10),
        deal="2000",
        supplier="广东某科技有限公司",
        code="",
    )
    valid, issues = clean_small_purchase_records([r1, r2], config.fragmented)
    assert len(valid) == 1
    assert valid[0].deal_amount == Decimal("2000")
    assert any("申请编号重复" in issue.reason for issue in issues)

    # 验证唯一同名信用代码回填，以及多代码不回填
    s1 = make_small(project_id="S1", supplier="甲公司", code="CODE-A")
    s2 = make_small(project_id="S2", supplier="甲公司", code="")
    s3 = make_small(project_id="S3", supplier="乙公司", code="CODE-B1")
    s4 = make_small(project_id="S4", supplier="乙公司", code="CODE-B2")
    s5 = make_small(project_id="S5", supplier="乙公司", code="")
    code_map = build_supplier_code_map([s1, s2, s3, s4, s5])
    assert supplier_key(s2, code_map) == "CODE:CODE-A"
    assert supplier_key(s5, code_map) == "NAME:乙公司"


def test_quote_mode_guard_and_date_fallback_column(config) -> None:
    # 非下浮点报价即使有下浮率也不误折算
    total_mode = make_small(project_id="Q1", budget="10000", deal=None)
    total_mode.quote_mode = "总价报价"
    total_mode.discount_rate = Decimal("20")

    # 配置 date_fallback_column = "notice_time" 时不回退 result_time
    cfg_no_rt = replace(config.fragmented, date_fallback_column="notice_time")
    no_notice = make_small(
        project_id="Q2",
        notice=None,
        result_time=datetime(2026, 2, 1),
    )
    valid, _ = clean_small_purchase_records([total_mode, no_notice], cfg_no_rt)
    assert valid == []


def test_config_validation_raises_config_error(config) -> None:
    bad_col = {**config.raw}
    bad_col["columns"] = {
        **config.raw["columns"],
        "project_ledger": {
            "sheet_name": "项目台账",
            "header_row": 1,
            "columns": {"unit": "项目单位"},
        },
    }
    with pytest.raises(ConfigError, match="缺少必需逻辑列"):
        config_from_dict(bad_col)

    bad_prefix = {
        **config.raw,
        "naming": {**config.raw["naming"], "boilerplate_prefixes": ["[unclosed"]},
    }
    with pytest.raises(ConfigError, match="正则无效"):
        config_from_dict(bad_prefix)


def test_scale_anomaly_and_null_budget_logged_without_mutation(config) -> None:
    small_unit = make_small(
        project_id="SA1",
        name="疑填万元项目",
        budget="4.92",
        deal="4.18",
    )
    small_unit.row_number = 170
    unit_price_mismatch = make_small(
        project_id="SA2",
        name="单价填报项目",
        budget="42000",
        deal="170",
    )
    unit_price_mismatch.row_number = 2455
    null_budget = make_small(
        project_id="NB1",
        name="概算为空项目",
        budget=None,
        deal="12000",
    )
    null_budget.row_number = 300

    details: list[DataQualityDetail] = []
    valid, issues = clean_small_purchase_records(
        [small_unit, unit_price_mismatch, null_budget],
        config.fragmented,
        details_out=details,
    )

    assert len(valid) == 3
    by_id = {item.project_id: item for item in valid}
    assert by_id["SA1"].budget_amount == Decimal("4.92")
    assert by_id["SA1"].deal_amount == Decimal("4.18")
    assert by_id["SA2"].deal_amount == Decimal("170")

    reasons = {issue.reason: issue.count for issue in issues}
    assert reasons["金额量级异常（疑似万元误填或单价填报）"] == 2
    assert reasons["概算金额为空"] == 1
    assert any(d.row_number == 170 and d.project_id == "SA1" for d in details)
    assert any(d.row_number == 2455 and d.project_id == "SA2" for d in details)
    assert any(d.row_number == 300 and d.reason == "概算金额为空" for d in details)


def test_category_supplier_code_dedup_and_ledger_quality_details(config) -> None:
    assert normalize_category("工程服务") == "服务"
    assert normalize_category("货物类") == "货物"
    assert normalized_supplier_code("无") == ""
    assert normalized_supplier_code("/") == ""
    assert normalized_supplier_code("—") == ""

    collector = QualityCollector("测试")
    collector.add(
        "测试问题",
        project_id="P1",
        project_name="项目一",
        row_number=10,
        unit="测试局",
        status="采购完成",
    )
    collector.add(
        "测试问题",
        project_id="P1",
        project_name="项目一",
        row_number=11,
        unit="测试局",
        status="采购完成",
    )
    assert collector.issues()[0].samples == ["P1|项目一"]
    assert len(collector.details()) == 2

    # _is_better_project 不得让概算为空覆盖非空概算，且记录有效分母排除明细
    p_nonnull = make_project(
        project_id="DUP1",
        budget="2000000",
        announcement=datetime(2026, 1, 1),
    )
    p_null_newer = make_project(
        project_id="DUP1",
        budget=None,
        announcement=datetime(2026, 2, 1),
    )
    p_bad_status = make_project(project_id="BAD1", status="编制申请单")
    p_no_date = make_project(project_id="NODATE1", announcement=None)
    p_no_budget = make_project(project_id="NOBUD1", budget=None)

    ledger_details: list[DataQualityDetail] = []
    deduped, effective, ledger_issues = clean_project_ledger_records(
        [p_nonnull, p_null_newer, p_bad_status, p_no_date, p_no_budget],
        config.should_tender,
        details_out=ledger_details,
    )
    dup_kept = next(item for item in deduped if item.project_id == "DUP1")
    assert dup_kept.budget_amount == Decimal("2000000")
    assert len(effective) == 1 and effective[0].project_id == "DUP1"

    ledger_reasons = {issue.reason for issue in ledger_issues}
    assert "有效分母排除：项目状态不符合" in ledger_reasons
    assert "有效分母排除：中标公告时间为空" in ledger_reasons
    assert "有效分母排除：概算金额为空" in ledger_reasons
    assert len(ledger_details) == 4
