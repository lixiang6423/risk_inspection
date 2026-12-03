from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from risk_inspection.cli import _filter_result, main
from risk_inspection.config import load_config
from risk_inspection.pipeline import analyze
from risk_inspection.sources import DataSourceError, ExcelDataSource

from helpers import (
    PROJECT_LEDGER_HEADERS,
    SMALL_PURCHASE_HEADERS,
    write_xlsx,
)


def small_row(
    seq: int,
    name: str,
    project_id: str,
    category: str,
    unit: str,
    budget: int,
    supplier: str,
    code: str,
    deal: int,
    notice: datetime,
    status: str = "采购完成",
) -> list:
    return [
        seq,
        name,
        project_id,
        category,
        unit,
        "测试部门",
        budget,
        "总价报价",
        "是",
        None,
        None,
        notice,
        notice,
        supplier,
        code,
        deal,
        None,
        None,
        None,
        status,
    ]


def build_files(tmp_path: Path):
    small_path = write_xlsx(
        tmp_path / "项目查询.xlsx",
        SMALL_PURCHASE_HEADERS,
        [
            small_row(1, "办公用品采购", "LX001", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 1, 10)),
            small_row(2, "办公用品采购", "LX002", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 2, 10)),
            small_row(3, "办公用品采购", "LX003", "货物", "测试供电局", 25000, "供应商甲", "C1", 20000, datetime(2026, 3, 10)),
            small_row(4, "车辆租赁", "LX004", "服务", "测试供电局", 20000, "供应商丁", "C4", 1000, datetime(2026, 1, 15)),
        ],
        sheet_name="项目查询 ",
        header_row=2,
    )
    project_path = write_xlsx(
        tmp_path / "项目台账.xlsx",
        PROJECT_LEDGER_HEADERS,
        [
            ["广州供电局", "2026年办公家具采购", "PRJ001", "货物", "中标公告", "公开谈判", 3_000_000, datetime(2026, 1, 15)],
            ["广州供电局", "2026年办公家具采购", "PRJ001", "货物", "中标公告", "公开谈判", 3_000_000, datetime(2026, 1, 15)],
            ["广州供电局", "2026年配网改造工程", "PRJ002", "工程", "项目完成", "邀请竞价", 5_000_000, datetime(2026, 2, 20)],
            ["广州供电局", "2026年印刷服务", "PRJ003", "服务", "中标公告", "公开竞价", 500_000, datetime(2026, 3, 20)],
        ],
        sheet_name="项目台账",
        header_row=1,
    )
    return small_path, project_path


def test_pipeline_end_to_end(tmp_path, config_path) -> None:
    small_path, project_path = build_files(tmp_path)
    config = load_config(config_path)
    source = ExcelDataSource(
        config, project_ledger_path=project_path, small_purchase_path=small_path
    )
    result = analyze(config, source)

    assert result.run.total_rows["small_purchase"] == 4
    assert result.run.valid_rows["small_purchase"] == 4
    assert result.run.project_ledger_alert_count == 2
    assert result.run.fragmented_alert_count == 3
    assert result.run.alert_count == 5

    year_count = next(
        item
        for item in result.indicators
        if item.indicator_code == "FRAGMENTED_PROJECT_COUNT"
        and item.period_type == "YEAR"
        and item.period_key == "2026"
        and item.unit == "测试供电局"
    )
    assert year_count.value == 3

    tender_count = next(
        item
        for item in result.indicators
        if item.indicator_code == "SHOULD_TENDER_PROJECT_COUNT"
        and item.period_type == "YEAR"
        and item.period_key == "2026"
        and item.unit == "广州供电局"
    )
    assert tender_count.value == 2

    # FIX-12c: pipeline 中项目台账去重只记录一次，不与 should_tender 重复计入
    dup_issues = [
        issue for issue in result.quality if "项目编号重复" in issue.reason
    ]
    assert len(dup_issues) == 1
    assert dup_issues[0].count == 1
    assert any(d.project_id == "PRJ001" for d in result.quality_details)


def test_filter_result_by_period_and_unit(tmp_path, config_path) -> None:
    small_path, project_path = build_files(tmp_path)
    config = load_config(config_path)
    source = ExcelDataSource(
        config, project_ledger_path=project_path, small_purchase_path=small_path
    )
    result = analyze(config, source)
    filtered = _filter_result(result, "2026-01", "测试供电局")

    assert filtered.run.project_ledger_alert_count == 0
    assert filtered.run.fragmented_alert_count == 1
    assert all(alert.unit == "测试供电局" for alert in filtered.alerts)
    assert all(alert.period_key == "2026-01" for alert in filtered.alerts)
    assert all(
        indicator.period_type == "MONTH"
        and indicator.period_key == "2026-01"
        and indicator.unit == "测试供电局"
        for indicator in filtered.indicators
    )
    assert all(row["unit"] == "测试供电局" for row in filtered.groups)
    assert all(
        row["unit"] == "测试供电局" and row["period_key"] == "2026-01"
        for row in filtered.name_samples
    )

    year_filtered = _filter_result(result, "2026", "测试供电局")
    period_types = {ind.period_type for ind in year_filtered.indicators}
    assert period_types == {"YEAR", "MONTH"}
    assert len(year_filtered.groups) == 1
    assert year_filtered.groups[0]["matched_rules"] == "R1,R3"
    assert year_filtered.groups[0]["group_id"] == "GRP-0001"
    assert len(year_filtered.name_samples) == 4

    other_unit = _filter_result(result, "2026", "广州供电局")
    assert other_unit.groups == []
    assert other_unit.name_samples == []

    # P2-3: 过滤后 groups 附带本期项目数与本期成交金额
    assert filtered.groups[0]["period_project_count"] == 1
    assert filtered.groups[0]["period_total"] == 20000

    # P2-7: 非法月份报错
    with pytest.raises(ValueError, match="01~12"):
        _filter_result(result, "2026-13", None)


def test_excel_column_matching_rejects_ambiguous_or_reverse_substring(
    tmp_path, config_path
) -> None:
    bad_path = write_xlsx(
        tmp_path / "错列台账.xlsx",
        ["项目单位", "名称", "项目编号", "项目类别", "项目状态", "采购方式", "概算金额（元）", "中标公告发布时间"],
        [["广州供电局", "项目A", "P1", "货物", "中标公告", "公开谈判", 2000000, datetime(2026, 1, 1)]],
        sheet_name="项目台账",
        header_row=1,
    )
    config = load_config(config_path)
    source = ExcelDataSource(config, project_ledger_path=bad_path)
    with pytest.raises(DataSourceError, match="缺少列：项目名称"):
        source.load_project_ledger()

    ambig_path = write_xlsx(
        tmp_path / "歧义列.xlsx",
        ["项目单位", "项目名称1", "项目名称2", "项目编号", "项目类别", "项目状态", "采购方式", "概算金额（元）", "中标公告发布时间"],
        [["广州供电局", "项目A", "项目B", "P1", "货物", "中标公告", "公开谈判", 2000000, datetime(2026, 1, 1)]],
        sheet_name="项目台账",
        header_row=1,
    )
    with pytest.raises(DataSourceError, match="缺少列：项目名称"):
        ExcelDataSource(config, project_ledger_path=ambig_path).load_project_ledger()


def test_config_and_schema_stay_in_sync() -> None:
    root = Path(__file__).resolve().parents[1]
    root_cfg = json.loads((root / "config" / "rules.json").read_text(encoding="utf-8"))
    pkg_cfg = json.loads(
        (root / "src" / "risk_inspection" / "default_config.json").read_text(
            encoding="utf-8"
        )
    )
    assert root_cfg == pkg_cfg

    root_sql = (root / "schema" / "sqlite.sql").read_text(encoding="utf-8")
    pkg_sql = (root / "src" / "risk_inspection" / "schema" / "sqlite.sql").read_text(
        encoding="utf-8"
    )
    assert root_sql == pkg_sql


def test_cli_records_failed_run_in_sqlite(tmp_path) -> None:
    output_dir = tmp_path / "out"
    code = main(
        [
            "analyze",
            "--project-ledger",
            str(tmp_path / "missing.xlsx"),
            "--output-dir",
            str(output_dir),
        ]
    )
    assert code == 2
    with sqlite3.connect(output_dir / "risk.db") as connection:
        row = connection.execute(
            "SELECT status, error_message FROM risk_run"
        ).fetchone()
        assert row is not None
        assert row[0] == "FAILED"
        assert "不存在" in row[1]


def test_cli_writes_excel_jsonl_and_sqlite(tmp_path, config_path, capsys) -> None:
    small_path, project_path = build_files(tmp_path)
    output_dir = tmp_path / "output"
    code = main(
        [
            "analyze",
            "--config",
            str(config_path),
            "--project-ledger",
            str(project_path),
            "--small-purchase",
            str(small_path),
            "--output-dir",
            str(output_dir),
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert "运行完成" in captured.out

    assert (output_dir / "风险巡查结果.xlsx").exists()
    assert (output_dir / "alerts.jsonl").exists()
    assert (output_dir / "risk.db").exists()

    with sqlite3.connect(output_dir / "risk.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM risk_run").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM risk_alert").fetchone()[0] == 5
        assert connection.execute("SELECT COUNT(*) FROM risk_indicator").fetchone()[0] > 0
        assert (
            connection.execute("SELECT COUNT(*) FROM risk_data_quality_detail").fetchone()[0]
            >= 1
        )
