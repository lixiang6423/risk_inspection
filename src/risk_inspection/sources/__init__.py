"""数据源实现。"""

from .base import DataSource, DataSourceError, LoadResult
from .excel import ExcelDataSource
from .memory import InMemoryDataSource

__all__ = [
    "DataSource",
    "DataSourceError",
    "ExcelDataSource",
    "InMemoryDataSource",
    "LoadResult",
]
