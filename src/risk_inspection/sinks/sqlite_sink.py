"""SQLite 预警输出示例。

表结构刻意保持通用：后续接 MySQL/PostgreSQL/Oracle 时，
按同样的字段映射实现 AlertSink 即可，规则引擎无需改动。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from ..models import AnalysisResult, RunMeta
from .base import to_jsonable

DDL_PATH = Path(__file__).resolve().parents[1] / "schema" / "sqlite.sql"


def _amount(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _timestamp(value: datetime | None) -> str | None:
    return value.isoformat(sep=" ", timespec="seconds") if value is not None else None


class SqliteAlertSink:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    @staticmethod
    def _ensure_schema(connection: sqlite3.Connection) -> None:
        migration_columns = {
            "risk_data_quality": {"issue_type": "TEXT"},
            "risk_alert": {
                "unit_type": "TEXT",
                "matched_rules": "TEXT",
                "group_key": "TEXT",
                "group_id": "TEXT",
                "window_start": "TEXT",
                "window_end": "TEXT",
                "window_total": "NUMERIC",
                "window_project_count": "INTEGER",
                "related_project_ids": "TEXT",
                "evidence_json": "TEXT",
                "severity": "TEXT",
                "status": "TEXT",
            },
            "risk_run": {
                "config_snapshot": "TEXT",
                "error_message": "TEXT",
            },
        }
        # 先补齐老表缺失列，再执行建表和建索引脚本，避免新建索引因缺列失败
        for table_name, columns in migration_columns.items():
            existing = {
                row[1]
                for row in connection.execute(
                    f"PRAGMA table_info({table_name})"
                ).fetchall()
            }
            if not existing:
                continue
            for col_name, col_type in columns.items():
                if col_name not in existing:
                    connection.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"
                    )
        connection.executescript(DDL_PATH.read_text(encoding="utf-8"))

    @staticmethod
    def _upsert_run(connection: sqlite3.Connection, run: RunMeta) -> None:
        connection.execute(
            """
            INSERT OR REPLACE INTO risk_run (
                run_id, started_at, finished_at, status, source_files,
                total_rows, valid_rows, alert_count,
                project_ledger_alert_count, fragmented_alert_count,
                config_snapshot, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.run_id,
                _timestamp(run.started_at),
                _timestamp(run.finished_at),
                run.status,
                json.dumps(to_jsonable(run.source_files), ensure_ascii=False),
                json.dumps(to_jsonable(run.total_rows), ensure_ascii=False),
                json.dumps(to_jsonable(run.valid_rows), ensure_ascii=False),
                run.alert_count,
                run.project_ledger_alert_count,
                run.fragmented_alert_count,
                json.dumps(to_jsonable(run.config_snapshot), ensure_ascii=False),
                run.error_message,
            ),
        )

    def write_failed_run(self, run: RunMeta) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as connection:
            self._ensure_schema(connection)
            self._upsert_run(connection, run)
            connection.commit()

    def write(self, result: AnalysisResult) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        run = result.run
        created_at = datetime.now().isoformat(sep=" ", timespec="seconds")

        with sqlite3.connect(self.db_path) as connection:
            self._ensure_schema(connection)
            self._upsert_run(connection, run)

            connection.execute(
                "DELETE FROM risk_alert WHERE run_id = ?", (run.run_id,)
            )
            connection.execute(
                "DELETE FROM risk_indicator WHERE run_id = ?", (run.run_id,)
            )
            connection.execute(
                "DELETE FROM risk_data_quality WHERE run_id = ?", (run.run_id,)
            )
            connection.execute(
                "DELETE FROM risk_data_quality_detail WHERE run_id = ?", (run.run_id,)
            )

            for alert in result.alerts:
                alert_id = hashlib.sha1(
                    f"{run.run_id}|{alert.alert_key}".encode("utf-8")
                ).hexdigest()
                connection.execute(
                    """
                    INSERT OR REPLACE INTO risk_alert (
                        alert_id, run_id, alert_key, alert_type, rule_code, sub_rule,
                        period_type, period_key, business_date, unit_name, unit_type,
                        project_id, project_name, category, supplier_name, supplier_code,
                        budget_amount, deal_amount, risk_description, matched_rules,
                        group_key, group_id, window_start, window_end, window_total,
                        window_project_count, related_project_ids, evidence_json,
                        severity, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alert_id,
                        run.run_id,
                        alert.alert_key,
                        alert.alert_type,
                        alert.rule_code,
                        alert.sub_rule,
                        alert.period_type,
                        alert.period_key,
                        _timestamp(alert.business_date),
                        alert.unit,
                        alert.unit_type,
                        alert.project_id,
                        alert.project_name,
                        alert.category,
                        alert.supplier_name,
                        alert.supplier_code,
                        _amount(alert.budget_amount),
                        _amount(alert.deal_amount),
                        alert.risk_description,
                        alert.matched_rules,
                        alert.group_key,
                        alert.group_id,
                        _timestamp(alert.window_start),
                        _timestamp(alert.window_end),
                        _amount(alert.window_total),
                        alert.window_project_count,
                        json.dumps(
                            to_jsonable(alert.related_project_ids), ensure_ascii=False
                        ),
                        json.dumps(to_jsonable(alert.evidence), ensure_ascii=False),
                        alert.severity,
                        alert.status,
                        created_at,
                    ),
                )

            for indicator in result.indicators:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO risk_indicator (
                        run_id, indicator_code, indicator_name, period_type,
                        period_key, unit_name, indicator_value, value_unit,
                        numerator, denominator
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run.run_id,
                        indicator.indicator_code,
                        indicator.indicator_name,
                        indicator.period_type,
                        indicator.period_key,
                        indicator.unit,
                        _amount(indicator.value),
                        indicator.value_unit,
                        _amount(indicator.numerator),
                        _amount(indicator.denominator),
                    ),
                )

            for issue in result.quality:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO risk_data_quality (
                        run_id, source_name, issue_type, reason, issue_count, detail, samples
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run.run_id,
                        issue.source,
                        issue.issue_type,
                        issue.reason,
                        issue.count,
                        issue.detail,
                        json.dumps(issue.samples, ensure_ascii=False),
                    ),
                )
            if result.quality_details:
                connection.executemany(
                    """
                    INSERT INTO risk_data_quality_detail (
                        run_id, source_name, row_number, project_id, project_name,
                        unit_name, status, issue_type, reason, detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            run.run_id,
                            item.source,
                            item.row_number,
                            item.project_id,
                            item.project_name,
                            item.unit,
                            item.status,
                            item.issue_type,
                            item.reason,
                            item.detail,
                        )
                        for item in result.quality_details
                    ],
                )
            connection.commit()
