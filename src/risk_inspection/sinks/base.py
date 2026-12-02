"""预警输出协议与序列化工具。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from ..models import AnalysisResult, RiskAlert


class AlertSink(Protocol):
    def write(self, result: AnalysisResult) -> None:
        ...


class CompositeSink:
    """把结果同时写到多个输出端。"""

    def __init__(self, sinks: list[AlertSink]) -> None:
        self.sinks = sinks

    def write(self, result: AnalysisResult) -> None:
        for sink in self.sinks:
            sink.write(result)


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    return value


def alert_to_dict(alert: RiskAlert) -> dict[str, Any]:
    return to_jsonable(asdict(alert))
