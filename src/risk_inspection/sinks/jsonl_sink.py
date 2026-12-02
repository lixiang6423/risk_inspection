"""JSONL 预警输出，便于后续对接数据库或其他系统。"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import AnalysisResult
from .base import alert_to_dict


class JsonlAlertSink:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def write(self, result: AnalysisResult) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as handle:
            for alert in result.alerts:
                handle.write(
                    json.dumps(alert_to_dict(alert), ensure_ascii=False) + "\n"
                )
