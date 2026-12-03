"""Excel 数据源实现。"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Any, Callable

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.worksheet import Worksheet

from ..cleaning import normalize_category, normalize_text, parse_datetime, parse_decimal
from ..config import AppConfig, ColumnMapping
from ..models import DataQualityIssue, ProjectRecord, SmallPurchaseRecord
from .base import DataSourceError, LoadResult

LOGGER = logging.getLogger("risk_inspection")


class ExcelDataSource:
    """从导出的 xlsx（文件路径或字节流）读取项目台账和零星采购明细。"""

    def __init__(
        self,
        config: AppConfig,
        project_ledger_path: str | Path | None = None,
        small_purchase_path: str | Path | None = None,
        *,
        project_ledger_bytes: bytes | None = None,
        small_purchase_bytes: bytes | None = None,
        project_ledger_label: str = "",
        small_purchase_label: str = "",
    ) -> None:
        self.config = config
        self.project_ledger_path = (
            Path(project_ledger_path) if project_ledger_path else None
        )
        self.small_purchase_path = (
            Path(small_purchase_path) if small_purchase_path else None
        )
        self.project_ledger_bytes = project_ledger_bytes
        self.small_purchase_bytes = small_purchase_bytes
        self.project_ledger_label = project_ledger_label
        self.small_purchase_label = small_purchase_label

    def load_project_ledger(self) -> LoadResult:
        if self.project_ledger_path is None and self.project_ledger_bytes is None:
            return LoadResult(
                records=[],
                total_rows=0,
                source_file="",
                issues=[
                    DataQualityIssue(
                        source="项目台账",
                        reason="未提供项目台账文件，应招未招指标跳过",
                        issue_type="规则提示",
                    )
                ],
            )
        mapping = self.config.columns["project_ledger"]
        return self._load(
            self.project_ledger_path,
            mapping,
            self._build_project_record,
            "项目台账",
            raw_bytes=self.project_ledger_bytes,
            label=self.project_ledger_label,
        )

    def load_small_purchases(self) -> LoadResult:
        if self.small_purchase_path is None and self.small_purchase_bytes is None:
            return LoadResult(
                records=[],
                total_rows=0,
                source_file="",
                issues=[
                    DataQualityIssue(
                        source="零星采购明细",
                        reason="未提供零星采购明细文件，疑点零星采购指标跳过",
                        issue_type="规则提示",
                    )
                ],
            )
        mapping = self.config.columns["small_purchase"]
        return self._load(
            self.small_purchase_path,
            mapping,
            self._build_small_purchase_record,
            "零星采购明细",
            raw_bytes=self.small_purchase_bytes,
            label=self.small_purchase_label,
        )

    def _load(
        self,
        path: Path | None,
        mapping: ColumnMapping,
        builder: Callable[[dict[str, Any], int], Any],
        source_label: str,
        *,
        raw_bytes: bytes | None = None,
        label: str = "",
    ) -> LoadResult:
        stream: io.BytesIO | None = None
        if raw_bytes is not None:
            if not raw_bytes:
                raise DataSourceError(f"{source_label}文件内容为空")
            stream = io.BytesIO(raw_bytes)
            source_ref: Path | io.BytesIO = stream
            source_name = label or (str(path) if path else source_label)
        elif path is not None:
            if not path.exists():
                raise DataSourceError(f"{source_label}文件不存在：{path}")
            source_ref = path
            source_name = label or str(path)
        else:  # pragma: no cover - 防御分支
            raise DataSourceError(f"{source_label}未指定路径或字节流")

        try:
            workbook = load_workbook(source_ref, read_only=True, data_only=True)
        except (OSError, zipfile.BadZipFile, InvalidFileException, ValueError) as exc:
            if stream is not None:
                stream.close()
            raise DataSourceError(
                f"{source_label}无法作为合法 Excel (.xlsx) 读取：{exc}"
            ) from exc

        try:
            worksheet = self._select_sheet(workbook, mapping.sheet_name, source_label)
            header_row = next(
                worksheet.iter_rows(
                    min_row=mapping.header_row,
                    max_row=mapping.header_row,
                    values_only=True,
                ),
                (),
            )
            headers = [normalize_text(value) for value in header_row]
            indices = self._resolve_columns(
                headers, mapping.columns, source_label, mapping.optional_columns
            )

            records: list[Any] = []
            total_rows = 0
            data_start = mapping.header_row + 1
            for row_number, row in enumerate(
                worksheet.iter_rows(min_row=data_start, values_only=True), start=data_start
            ):
                if not any(normalize_text(value) for value in row):
                    continue
                total_rows += 1
                raw = {
                    key: row[index] if index < len(row) else None
                    for key, index in indices.items()
                }
                records.append(builder(raw, row_number))
            return LoadResult(
                records=records,
                total_rows=total_rows,
                source_file=source_name,
            )
        finally:
            workbook.close()
            if stream is not None:
                stream.close()

    @staticmethod
    def _select_sheet(workbook: Any, sheet_name: str, source_label: str) -> Worksheet:
        if not sheet_name:
            return workbook.worksheets[0]
        target = normalize_text(sheet_name)
        for worksheet in workbook.worksheets:
            if normalize_text(worksheet.title) == target:
                return worksheet
        for worksheet in workbook.worksheets:
            title = normalize_text(worksheet.title)
            if title.startswith(target) or target.startswith(title):
                return worksheet
        available = "、".join(worksheet.title for worksheet in workbook.worksheets)
        raise DataSourceError(
            f"{source_label}找不到工作表“{sheet_name}”，可用工作表：{available}"
        )

    @staticmethod
    def _match_column(
        normalized_headers: list[str], compact_headers: list[str], configured: str
    ) -> int | None:
        target = normalize_text(configured)
        if not target:
            return None
        index = next(
            (i for i, header in enumerate(normalized_headers) if header == target),
            None,
        )
        if index is not None:
            return index
        compact_target = "".join(target.split())
        index = next(
            (i for i, header in enumerate(compact_headers) if header == compact_target),
            None,
        )
        if index is not None:
            return index
        matches = [
            i
            for i, header in enumerate(compact_headers)
            if header and compact_target in header
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            LOGGER.warning(
                "列配置“%s”在表头中存在多个包含匹配（%s），为避免错列已跳过模糊匹配",
                configured,
                "、".join(normalized_headers[i] for i in matches),
            )
        return None

    @staticmethod
    def _resolve_columns(
        headers: list[str],
        columns: dict[str, str],
        source_label: str,
        optional_columns: dict[str, str] | None = None,
    ) -> dict[str, int]:
        indices: dict[str, int] = {}
        missing: list[str] = []
        normalized_headers = [normalize_text(header) for header in headers]
        compact_headers = ["".join(header.split()) for header in normalized_headers]
        for key, configured in columns.items():
            index = ExcelDataSource._match_column(
                normalized_headers, compact_headers, configured
            )
            if index is None:
                missing.append(configured)
            else:
                indices[key] = index
        if missing:
            actual = "、".join(header for header in headers if header)
            raise DataSourceError(
                f"{source_label}缺少列：{'、'.join(missing)}；实际表头：{actual}"
            )
        for key, configured in (optional_columns or {}).items():
            if key in indices:
                continue
            index = ExcelDataSource._match_column(
                normalized_headers, compact_headers, configured
            )
            if index is not None:
                indices[key] = index
        return indices

    @staticmethod
    def _build_project_record(raw: dict[str, Any], row_number: int) -> ProjectRecord:
        return ProjectRecord(
            unit=normalize_text(raw.get("unit")),
            project_name=normalize_text(raw.get("project_name")),
            project_id=normalize_text(raw.get("project_id")),
            category=normalize_category(raw.get("category")),
            status=normalize_text(raw.get("status")),
            procurement_method=normalize_text(raw.get("procurement_method")),
            budget_amount=parse_decimal(raw.get("budget_amount")),
            announcement_time=parse_datetime(raw.get("announcement_time")),
            parent_project_id=normalize_text(raw.get("parent_project_id")),
            row_number=row_number,
            raw={key: normalize_text(value) for key, value in raw.items()},
        )

    @staticmethod
    def _build_small_purchase_record(raw: dict[str, Any], row_number: int) -> SmallPurchaseRecord:
        discount_raw = raw.get("discount_rate")
        if isinstance(discount_raw, str):
            discount_raw = normalize_text(discount_raw).rstrip("%％")
        return SmallPurchaseRecord(
            unit=normalize_text(raw.get("unit")),
            project_name=normalize_text(raw.get("project_name")),
            project_id=normalize_text(raw.get("project_id")),
            category=normalize_category(raw.get("category")),
            budget_amount=parse_decimal(raw.get("budget_amount")),
            supplier_name=normalize_text(raw.get("supplier_name")),
            supplier_code=normalize_text(raw.get("supplier_code")),
            deal_amount=parse_decimal(raw.get("deal_amount")),
            notice_time=parse_datetime(raw.get("notice_time")),
            status=normalize_text(raw.get("status")),
            result_time=parse_datetime(raw.get("result_time")),
            quote_mode=normalize_text(raw.get("quote_mode")),
            discount_rate=parse_decimal(discount_raw),
            item_name=normalize_text(raw.get("item_name")),
            row_number=row_number,
            raw={key: normalize_text(value) for key, value in raw.items()},
        )
