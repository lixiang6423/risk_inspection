"""内存数据源实现：用于直接接收结构化 JSON 台账数组。"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..config import AppConfig, ColumnMapping
from ..models import DataQualityIssue, ProjectRecord, SmallPurchaseRecord
from .base import LoadResult
from .excel import ExcelDataSource


def _normalize_row(row: Mapping[str, Any], mapping: ColumnMapping) -> dict[str, Any]:
    """同时支持标准英文键名和配置中的中文列名。"""

    normalized: dict[str, Any] = dict(row)
    all_columns = {**mapping.columns, **mapping.optional_columns}
    for key, col_name in all_columns.items():
        if key not in normalized or normalized.get(key) is None:
            if col_name in row:
                normalized[key] = row[col_name]
    return normalized


class InMemoryDataSource:
    """从内存中的字典列表构造项目台账和零星采购数据源。"""

    def __init__(
        self,
        config: AppConfig,
        project_ledger_rows: Sequence[Mapping[str, Any]] | None = None,
        small_purchase_rows: Sequence[Mapping[str, Any]] | None = None,
        *,
        project_ledger_label: str = "json:project_ledger",
        small_purchase_label: str = "json:small_purchase",
    ) -> None:
        self.config = config
        self.project_ledger_rows = project_ledger_rows
        self.small_purchase_rows = small_purchase_rows
        self.project_ledger_label = project_ledger_label
        self.small_purchase_label = small_purchase_label

    def load_project_ledger(self) -> LoadResult:
        if self.project_ledger_rows is None:
            return LoadResult(
                records=[],
                total_rows=0,
                source_file="",
                issues=[
                    DataQualityIssue(
                        source="项目台账",
                        reason="未提供项目台账数据，应招未招指标跳过",
                        issue_type="规则提示",
                    )
                ],
            )
        mapping = self.config.columns["project_ledger"]
        records: list[ProjectRecord] = [
            ExcelDataSource._build_project_record(
                _normalize_row(row, mapping), row_number=index
            )
            for index, row in enumerate(self.project_ledger_rows, start=1)
        ]
        return LoadResult(
            records=records,
            total_rows=len(records),
            source_file=self.project_ledger_label,
        )

    def load_small_purchases(self) -> LoadResult:
        if self.small_purchase_rows is None:
            return LoadResult(
                records=[],
                total_rows=0,
                source_file="",
                issues=[
                    DataQualityIssue(
                        source="零星采购明细",
                        reason="未提供零星采购数据，疑点零星采购指标跳过",
                        issue_type="规则提示",
                    )
                ],
            )
        mapping = self.config.columns["small_purchase"]
        records: list[SmallPurchaseRecord] = [
            ExcelDataSource._build_small_purchase_record(
                _normalize_row(row, mapping), row_number=index
            )
            for index, row in enumerate(self.small_purchase_rows, start=1)
        ]
        return LoadResult(
            records=records,
            total_rows=len(records),
            source_file=self.small_purchase_label,
        )
