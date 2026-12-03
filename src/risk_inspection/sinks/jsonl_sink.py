"""JSONL 预警输出，便于后续对接数据库或其他系统。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from ..models import AnalysisResult
from .base import alert_to_dict


def iter_jsonl_lines(
    result: AnalysisResult, *, rule_code: str | None = None
) -> Iterator[str]:
    """逐条生成 JSONL 行，供文件写入与流式导出复用。"""

    for alert in result.alerts:
        if rule_code and alert.rule_code != rule_code:
            continue
        yield json.dumps(alert_to_dict(alert), ensure_ascii=False) + "\n"


class JsonlAlertSink:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def write(self, result: AnalysisResult) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as handle:
            for line in iter_jsonl_lines(result):
                handle.write(line)
