from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from risk_inspection.models import (
    AnalysisResult,
    DataQualityDetail,
    DataQualityIssue,
    IndicatorValue,
    RiskAlert,
    RunMeta,
)
from risk_inspection.sinks import ExcelReportSink, JsonlAlertSink, SqliteAlertSink


def build_result(run_id: str = "run1") -> AnalysisResult:
    run = RunMeta(
        run_id=run_id,
        started_at=datetime(2026, 1, 1, 10, 0, 0),
        finished_at=datetime(2026, 1, 1, 10, 0, 1),
        status="SUCCESS",
        source_files={"project_ledger": "a.xlsx", "small_purchase": "b.xlsx"},
        total_rows={"project_ledger": 1, "small_purchase": 1},
        valid_rows={"project_ledger": 1, "small_purchase": 1},
        alert_count=1,
        project_ledger_alert_count=1,
        fragmented_alert_count=0,
        config_snapshot={"demo": True},
    )
    alert = RiskAlert(
        alert_key="ST:1:2026-01",
        alert_type="应招未招",
        rule_code="SHOULD_TENDER",
        sub_rule="货物",
        period_type="MONTH",
        period_key="2026-01",
        business_date=datetime(2026, 1, 15),
        unit="A供电局",
        unit_type="项目单位",
        project_id="1",
        project_name="某货物采购",
        category="货物",
        budget_amount=Decimal("2000000"),
        risk_description="测试预警",
        evidence={"procurement_method": "公开谈判"},
    )
    indicator = IndicatorValue(
        indicator_code="SHOULD_TENDER_PROJECT_COUNT",
        indicator_name="规避招标风险项目数",
        period_type="YEAR",
        period_key="2026",
        unit="A供电局",
        value=Decimal("1"),
        value_unit="个",
    )
    quality = DataQualityIssue(
        source="项目台账", reason="测试问题", count=1, samples=["样例"]
    )
    quality_detail = DataQualityDetail(
        source="项目台账",
        row_number=2,
        project_id="1",
        project_name="某货物采购",
        unit="A供电局",
        status="中标公告",
        issue_type="数据异常",
        reason="测试问题",
        detail="明细说明",
    )
    return AnalysisResult(
        run=run,
        alerts=[alert],
        indicators=[indicator],
        quality=[quality],
        quality_details=[quality_detail],
    )


def test_sqlite_sink_keeps_history(tmp_path: Path) -> None:
    db_path = tmp_path / "risk.db"
    sink = SqliteAlertSink(db_path)
    sink.write(build_result("run1"))
    first = build_result("run2")
    sink.write(first)

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM risk_run").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM risk_alert").fetchone()[0] == 2
        assert (
            connection.execute("SELECT COUNT(*) FROM risk_indicator").fetchone()[0]
            == 2
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM risk_data_quality").fetchone()[0]
            == 2
        )
        row = connection.execute(
            "SELECT unit_name, budget_amount, evidence_json FROM risk_alert WHERE run_id = 'run1'"
        ).fetchone()
        assert row[0] == "A供电局"
        assert row[1] == 2000000.0
        assert json.loads(row[2])["procurement_method"] == "公开谈判"


def test_sqlite_sink_is_idempotent_for_same_run(tmp_path: Path) -> None:
    db_path = tmp_path / "risk.db"
    sink = SqliteAlertSink(db_path)
    result = build_result("run1")
    sink.write(result)
    sink.write(result)

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM risk_run").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM risk_alert").fetchone()[0] == 1


def test_excel_sink_writes_expected_sheets(tmp_path: Path) -> None:
    path = tmp_path / "risk.xlsx"
    ExcelReportSink(path).write(build_result())
    workbook = load_workbook(path)
    try:
        assert set(workbook.sheetnames) == {
            "指标汇总",
            "应招未招明细",
            "疑点明细",
            "疑点分组",
            "名称提取",
            "数据质量",
            "数据质量明细",
            "运行信息",
        }
        assert workbook["指标汇总"]["A2"].value == "SHOULD_TENDER_PROJECT_COUNT"
        assert [c.value for c in workbook["数据质量明细"][1]] == [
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
        assert workbook["数据质量明细"]["B2"].value == 2
        assert workbook["数据质量明细"]["I2"].value == "明细说明"
    finally:
        workbook.close()


def test_jsonl_sink(tmp_path: Path) -> None:
    path = tmp_path / "alerts.jsonl"
    JsonlAlertSink(path).write(build_result())
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["alert_key"] == "ST:1:2026-01"
    assert payload["budget_amount"] == "2000000"


def test_sqlite_sink_migrates_legacy_quality_table_and_failed_run(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE risk_data_quality (
                run_id TEXT NOT NULL,
                source_name TEXT,
                reason TEXT,
                issue_count INTEGER,
                detail TEXT,
                samples TEXT
            )
            """
        )

    sink = SqliteAlertSink(db_path)
    sink.write(build_result("run1"))
    failed = RunMeta(
        run_id="run_fail",
        started_at=datetime(2026, 1, 2, 10, 0, 0),
        finished_at=datetime(2026, 1, 2, 10, 0, 1),
        status="FAILED",
        error_message="boom",
    )
    sink.write_failed_run(failed)

    with sqlite3.connect(db_path) as connection:
        cols = {
            row[1]
            for row in connection.execute("PRAGMA table_info(risk_data_quality)").fetchall()
        }
        assert "issue_type" in cols
        qrow = connection.execute(
            "SELECT issue_type FROM risk_data_quality WHERE run_id = 'run1'"
        ).fetchone()
        assert qrow[0] == "数据异常"
        frow = connection.execute(
            "SELECT status, error_message FROM risk_run WHERE run_id = 'run_fail'"
        ).fetchone()
        assert frow == ("FAILED", "boom")
        indexes = {
            row[1]
            for row in connection.execute("PRAGMA index_list(risk_alert)").fetchall()
        }
        assert "idx_risk_alert_project" in indexes
        assert "idx_risk_alert_key" in indexes
        quality_indexes = {
            row[1]
            for row in connection.execute("PRAGMA index_list(risk_data_quality)").fetchall()
        }
        assert "idx_risk_quality_run" in quality_indexes
        detail_rows = connection.execute(
            "SELECT row_number, project_id, detail FROM risk_data_quality_detail WHERE run_id = 'run1'"
        ).fetchall()
        assert detail_rows == [(2, "1", "明细说明")]


def test_excel_sink_rounding_half_up_and_quality_type(tmp_path: Path) -> None:
    result = build_result()
    result.run.config_snapshot = {"huge": "x" * 34000}
    result.alerts[0].budget_amount = Decimal("10050")
    result.name_samples = [
        {
            "project_id": "1",
            "unit": "A供电局",
            "period_key": "2026-01",
            "project_name": "某货物采购",
            "category": "货物",
            "extracted_name": "某货物",
            "canonical_name": "某货物",
            "match_method": "exact",
            "match_score": 1.0,
        }
    ]
    result.groups = [
        {
            "unit": "A供电局",
            "rule": "R1",
            "group_key": "A供电局|货物|办公用品",
            "item_name": "办公用品",
            "supplier_name": "",
            "match_method": "prototype",
            "min_similarity": 0.91,
            "window_start": datetime(2026, 1, 1),
            "window_end": datetime(2026, 7, 1),
            "total": Decimal("60000"),
            "project_count": 3,
            "period_project_count": 1,
            "period_total": Decimal("20000"),
            "project_ids": ["1", "2", "3"],
        }
    ]
    path = tmp_path / "rounding.xlsx"
    ExcelReportSink(path).write(result)
    workbook = load_workbook(path)
    try:
        assert workbook["应招未招明细"]["I2"].value == 1.01
        assert workbook["应招未招明细"]["I2"].number_format == "0.00"
        group_headers = [c.value for c in workbook["疑点分组"][1]]
        assert "分组编号" in group_headers
        assert "所属分组编号" in [c.value for c in workbook["疑点明细"][1]]
        sim_col = group_headers.index("最低相似度") + 1
        total_col = group_headers.index("整组成交合计（元）") + 1
        assert workbook["疑点分组"].cell(row=2, column=sim_col).number_format == "0.00"
        assert workbook["疑点分组"].cell(row=2, column=total_col).number_format == "0.00"
        assert workbook["数据质量"]["B1"].value == "问题类别"
        assert workbook["数据质量"]["B2"].value == "数据异常"
        assert workbook["名称提取"]["B1"].value == "承办单位"
        assert workbook["名称提取"]["C1"].value == "期间"
        assert workbook["名称提取"]["H1"].value == "匹配方式"
        assert "本期项目数" in group_headers
        snapshot_val = workbook["运行信息"]["B11"].value
        assert isinstance(snapshot_val, str)
        assert len(snapshot_val) <= 32767
        assert snapshot_val.endswith("... (truncated)")
    finally:
        workbook.close()
