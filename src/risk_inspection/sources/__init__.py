"""数据源实现。"""

from .base import DataSource, DataSourceError, LoadResult
from .excel import ExcelDataSource

__all__ = ["DataSource", "DataSourceError", "ExcelDataSource", "LoadResult"]
