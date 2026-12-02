"""数据源协议。后续接入数据库时实现同一协议即可。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import DataQualityIssue


@dataclass
class LoadResult:
    records: list[Any]
    total_rows: int
    source_file: str
    issues: list[DataQualityIssue] = field(default_factory=list)


class DataSourceError(RuntimeError):
    """数据源不可用或列映射不匹配。"""


class DataSource(Protocol):
    def load_project_ledger(self) -> LoadResult:
        ...

    def load_small_purchases(self) -> LoadResult:
        ...
