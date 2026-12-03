"""无落库内存任务调度器：后台线程执行、真实阶段进度、SSE 广播、TTL 回收与 Webhook。"""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from ..config import AppConfig
from ..models import AnalysisResult, ProgressCallback
from ..pipeline import analyze, filter_result
from ..sources.base import DataSource
from .schemas import ApiError
from .serializers import build_summary, serialize_result

LOGGER = logging.getLogger("risk_inspection.api")

STAGE_LABELS: dict[str, str] = {
    "QUEUED": "任务已入队，等待执行",
    "LOADING_EXCEL": "读取台账数据",
    "CLEANING": "数据清洗与去重",
    "SHOULD_TENDER": "应招未招规则检测",
    "SEMANTIC_NAMING": "标的名称提取与语义向量归一",
    "FRAGMENTED_RULE": "疑点零星采购滑窗与聚类",
    "AGGREGATING": "月度/年度核心指标聚合",
    "SUCCESS": "分析完成",
    "FAILED": "分析失败",
}

TERMINAL_STATUSES = frozenset({"SUCCESS", "FAILED"})


@dataclass
class TaskRecord:
    task_id: str
    status: str = "QUEUED"
    progress: int = 0
    stage: str = "QUEUED"
    stage_label: str = STAGE_LABELS["QUEUED"]
    message: str = "任务已入队，等待执行"
    metrics: dict[str, Any] = field(default_factory=dict)
    stage_history: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    started_at: datetime | None = None
    updated_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    created_mono: float = field(default_factory=time.monotonic)
    started_mono: float | None = None
    expires_mono: float | None = None
    error_message: str = ""
    error_code: int | None = None
    source_files: dict[str, str] = field(default_factory=dict)
    period: str | None = None
    unit: str | None = None
    callback_url: str | None = None
    callback_include_result: bool = False
    callback_status: str = "NONE"
    result: AnalysisResult | None = None
    subscribers: list[queue.Queue[dict[str, Any]]] = field(default_factory=list)

    def to_progress_dict(self) -> dict[str, Any]:
        elapsed_ms = 0
        anchor = self.started_mono or self.created_mono
        if self.finished_at is not None and self.started_at is not None:
            elapsed_ms = max(
                int((self.finished_at - self.started_at).total_seconds() * 1000), 0
            )
        elif self.status in {"RUNNING", "QUEUED"}:
            elapsed_ms = max(int((time.monotonic() - anchor) * 1000), 0)
        return {
            "task_id": self.task_id,
            "status": self.status,
            "progress": self.progress,
            "stage": self.stage,
            "stage_label": self.stage_label,
            "message": self.message,
            "metrics": dict(self.metrics),
            "stage_history": list(self.stage_history),
            "source_files": dict(self.source_files),
            "period": self.period,
            "unit": self.unit,
            "callback_status": self.callback_status,
            "started_at": self.started_at.isoformat(timespec="seconds")
            if self.started_at
            else None,
            "updated_at": self.updated_at.isoformat(timespec="seconds"),
            "finished_at": self.finished_at.isoformat(timespec="seconds")
            if self.finished_at
            else None,
            "elapsed_ms": elapsed_ms,
            "error_message": self.error_message,
        }


class TaskManager:
    """进程内异步/同步任务调度、进度推送与内存结果缓存管理。"""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        ttl_seconds: int = 1800,
        max_cached_tasks: int = 20,
    ) -> None:
        self.ttl_seconds = max(ttl_seconds, 0)
        self.max_cached_tasks = max(max_cached_tasks, 1)
        self._executor = ThreadPoolExecutor(
            max_workers=max(max_workers, 1), thread_name_prefix="risk-task"
        )
        self._lock = threading.RLock()
        self._tasks: dict[str, TaskRecord] = {}
        self._order: list[str] = []

    def submit_async(
        self,
        *,
        config: AppConfig,
        source: DataSource,
        source_files: dict[str, str],
        period: str | None = None,
        unit: str | None = None,
        callback_url: str | None = None,
        callback_include_result: bool = False,
    ) -> TaskRecord:
        record = self._create_record(
            source_files=source_files,
            period=period,
            unit=unit,
            callback_url=callback_url,
            callback_include_result=callback_include_result,
        )
        with self._lock:
            self._evict_locked()
            self._tasks[record.task_id] = record
            self._order.append(record.task_id)

        self._executor.submit(self._execute_task, record.task_id, config, source)
        return record

    def run_sync(
        self,
        *,
        config: AppConfig,
        source: DataSource,
        source_files: dict[str, str],
        period: str | None = None,
        unit: str | None = None,
        keep_in_memory: bool = False,
        callback_url: str | None = None,
        callback_include_result: bool = False,
    ) -> TaskRecord:
        record = self._create_record(
            source_files=source_files,
            period=period,
            unit=unit,
            callback_url=callback_url,
            callback_include_result=callback_include_result,
        )
        with self._lock:
            self._evict_locked()
            self._tasks[record.task_id] = record
            self._order.append(record.task_id)

        self._execute_task(record.task_id, config, source)
        with self._lock:
            finished = self._tasks.get(record.task_id) or record
            if not keep_in_memory:
                self._tasks.pop(record.task_id, None)
                if record.task_id in self._order:
                    self._order.remove(record.task_id)
        return finished

    def list_tasks(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            self._evict_locked()
            items = [
                self._tasks[tid].to_progress_dict()
                for tid in reversed(self._order)
                if tid in self._tasks
            ]
        if status:
            target = status.upper()
            items = [item for item in items if item["status"] == target]
        return items

    def get_record(self, task_id: str) -> TaskRecord:
        with self._lock:
            self._evict_locked()
            resolved_id = self._resolve_task_id_locked(task_id)
            record = self._tasks.get(resolved_id)
            if record is None:
                raise ApiError(404, 40401, f"任务不存在或已过期：{task_id}")
            return record

    def get_completed_result(self, task_id: str) -> tuple[TaskRecord, AnalysisResult]:
        record = self.get_record(task_id)
        if record.status in {"QUEUED", "RUNNING"}:
            raise ApiError(
                409,
                40901,
                f"任务 {record.task_id} 正在执行中（{record.progress}% - {record.stage_label}），请稍后再试",
                detail=record.to_progress_dict(),
            )
        if record.status == "FAILED":
            raise ApiError(
                record.error_code and 400 or 500,
                record.error_code or 50000,
                f"任务 {record.task_id} 执行失败：{record.error_message}",
                detail=record.to_progress_dict(),
            )
        if record.result is None:
            raise ApiError(404, 40401, f"任务 {record.task_id} 结果已释放")
        return record, record.result

    def delete_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            self._evict_locked()
            resolved_id = self._resolve_task_id_locked(task_id)
            record = self._tasks.get(resolved_id)
            if record is None:
                raise ApiError(404, 40401, f"任务不存在或已释放：{task_id}")
            if record.status in {"QUEUED", "RUNNING"}:
                raise ApiError(
                    409,
                    40901,
                    f"任务 {record.task_id} 正在执行中，无法释放",
                    detail=record.to_progress_dict(),
                )
            self._tasks.pop(resolved_id, None)
            if resolved_id in self._order:
                self._order.remove(resolved_id)
            return {"task_id": resolved_id, "released": True}

    def stats(self) -> dict[str, int]:
        with self._lock:
            self._evict_locked()
            active = sum(
                1 for r in self._tasks.values() if r.status in {"QUEUED", "RUNNING"}
            )
            return {
                "active_tasks": active,
                "cached_tasks": len(self._tasks),
                "ttl_seconds": self.ttl_seconds,
            }

    @contextmanager
    def subscribe(self, task_id: str) -> Iterator[tuple[TaskRecord, queue.Queue[dict[str, Any]]]]:
        subscriber: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._evict_locked()
            resolved_id = self._resolve_task_id_locked(task_id)
            record = self._tasks.get(resolved_id)
            if record is None:
                raise ApiError(404, 40401, f"任务不存在或已过期：{task_id}")
            record.subscribers.append(subscriber)
            subscriber.put(record.to_progress_dict())
        try:
            yield record, subscriber
        finally:
            with self._lock:
                if subscriber in record.subscribers:
                    record.subscribers.remove(subscriber)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=False)

    def _create_record(
        self,
        *,
        source_files: dict[str, str],
        period: str | None,
        unit: str | None,
        callback_url: str | None,
        callback_include_result: bool,
    ) -> TaskRecord:
        now = datetime.now()
        task_id = f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        return TaskRecord(
            task_id=task_id,
            status="QUEUED",
            progress=0,
            stage="QUEUED",
            stage_label=STAGE_LABELS["QUEUED"],
            message=STAGE_LABELS["QUEUED"],
            created_at=now,
            updated_at=now,
            source_files=source_files,
            period=period,
            unit=unit,
            callback_url=callback_url,
            callback_include_result=callback_include_result,
            callback_status="PENDING" if callback_url else "NONE",
            stage_history=[
                {
                    "stage": "QUEUED",
                    "stage_label": STAGE_LABELS["QUEUED"],
                    "progress": 0,
                    "at": now.isoformat(timespec="seconds"),
                    "elapsed_ms": 0,
                }
            ],
        )

    def _resolve_task_id_locked(self, task_id: str) -> str:
        if task_id != "latest":
            return task_id
        for tid in reversed(self._order):
            if tid in self._tasks:
                return tid
        return task_id

    def _evict_locked(self) -> None:
        now_mono = time.monotonic()
        expired = [
            tid
            for tid, rec in self._tasks.items()
            if rec.status in TERMINAL_STATUSES
            and rec.expires_mono is not None
            and now_mono >= rec.expires_mono
        ]
        for tid in expired:
            self._tasks.pop(tid, None)
            if tid in self._order:
                self._order.remove(tid)

        terminal_ids = [
            tid
            for tid in self._order
            if tid in self._tasks and self._tasks[tid].status in TERMINAL_STATUSES
        ]
        while len(terminal_ids) > self.max_cached_tasks:
            oldest_id = terminal_ids.pop(0)
            self._tasks.pop(oldest_id, None)
            if oldest_id in self._order:
                self._order.remove(oldest_id)

    def _update_progress(
        self,
        task_id: str,
        stage: str,
        progress: int,
        message: str,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            now = datetime.now()
            record.status = "RUNNING"
            record.stage = stage
            record.stage_label = STAGE_LABELS.get(stage, stage)
            record.progress = max(0, min(int(progress), 99))
            record.message = message
            record.updated_at = now
            if metrics:
                record.metrics.update(metrics)

            last_hist = record.stage_history[-1] if record.stage_history else None
            if (
                last_hist is None
                or last_hist["stage"] != stage
                or last_hist["progress"] != record.progress
            ):
                anchor = record.started_mono or record.created_mono
                record.stage_history.append(
                    {
                        "stage": stage,
                        "stage_label": record.stage_label,
                        "progress": record.progress,
                        "at": now.isoformat(timespec="seconds"),
                        "elapsed_ms": max(int((time.monotonic() - anchor) * 1000), 0),
                    }
                )
            snapshot = record.to_progress_dict()
            subscribers = list(record.subscribers)

        for sub in subscribers:
            sub.put(snapshot)

    def _execute_task(
        self, task_id: str, config: AppConfig, source: DataSource
    ) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            now = datetime.now()
            record.status = "RUNNING"
            record.started_at = now
            record.started_mono = time.monotonic()
            record.updated_at = now

        def on_progress(
            stage: str, progress: int, message: str, metrics: dict[str, Any] | None
        ) -> None:
            self._update_progress(task_id, stage, progress, message, metrics)

        try:
            raw_result = analyze(
                config, source, on_progress=on_progress, run_id=task_id
            )
            filtered = filter_result(raw_result, record.period, record.unit)
        except Exception as exc:
            from ..config import ConfigError
            from ..sources.base import DataSourceError

            err_code = (
                40002
                if isinstance(exc, (ConfigError, DataSourceError))
                else 40001 if isinstance(exc, ValueError) else 50000
            )
            if err_code == 50000:
                LOGGER.exception("后台分析任务 %s 执行失败", task_id)
            else:
                LOGGER.warning("分析任务 %s 输入或配置异常：%s", task_id, exc)
            self._mark_failed(task_id, str(exc), err_code)
            self._maybe_callback(task_id)
            return

        self._mark_success(task_id, filtered)
        self._maybe_callback(task_id)

    def _mark_success(self, task_id: str, result: AnalysisResult) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            now = datetime.now()
            record.result = result
            record.status = "SUCCESS"
            record.stage = "SUCCESS"
            record.stage_label = STAGE_LABELS["SUCCESS"]
            record.progress = 100
            record.message = (
                f"分析完成：应招未招 {result.run.project_ledger_alert_count} 条，"
                f"疑点零星采购 {result.run.fragmented_alert_count} 条，"
                f"分组 {len(result.groups)} 组"
            )
            record.metrics.update(
                {
                    "should_tender_alerts": result.run.project_ledger_alert_count,
                    "fragmented_alerts": result.run.fragmented_alert_count,
                    "group_count": len(result.groups),
                    "indicator_count": len(result.indicators),
                    "name_sample_count": len(result.name_samples),
                }
            )
            record.finished_at = now
            record.updated_at = now
            record.expires_mono = time.monotonic() + self.ttl_seconds
            anchor = record.started_mono or record.created_mono
            record.stage_history.append(
                {
                    "stage": "SUCCESS",
                    "stage_label": record.stage_label,
                    "progress": 100,
                    "at": now.isoformat(timespec="seconds"),
                    "elapsed_ms": max(int((time.monotonic() - anchor) * 1000), 0),
                }
            )
            snapshot = record.to_progress_dict()
            subscribers = list(record.subscribers)

        for sub in subscribers:
            sub.put(snapshot)

    def _mark_failed(self, task_id: str, error_message: str, error_code: int) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            now = datetime.now()
            record.status = "FAILED"
            record.stage = "FAILED"
            record.stage_label = STAGE_LABELS["FAILED"]
            record.message = error_message
            record.error_message = error_message
            record.error_code = error_code
            record.finished_at = now
            record.updated_at = now
            record.expires_mono = time.monotonic() + self.ttl_seconds
            anchor = record.started_mono or record.created_mono
            record.stage_history.append(
                {
                    "stage": "FAILED",
                    "stage_label": record.stage_label,
                    "progress": record.progress,
                    "at": now.isoformat(timespec="seconds"),
                    "elapsed_ms": max(int((time.monotonic() - anchor) * 1000), 0),
                }
            )
            snapshot = record.to_progress_dict()
            subscribers = list(record.subscribers)

        for sub in subscribers:
            sub.put(snapshot)

    def _maybe_callback(self, task_id: str) -> None:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None or not record.callback_url:
                return
            callback_url = record.callback_url
            payload: dict[str, Any] = {
                "task_id": record.task_id,
                "status": record.status,
                "progress": record.progress,
                "stage": record.stage,
                "message": record.message,
                "error_message": record.error_message,
                "result_url": f"/api/v1/tasks/{record.task_id}/result",
                "excel_url": f"/api/v1/tasks/{record.task_id}/exports/excel",
            }
            if record.result is not None:
                payload["summary"] = build_summary(record.result)
                if record.callback_include_result:
                    payload["result"] = serialize_result(record.result)

        delivered = False
        delays = (0.0, 0.5, 1.5)
        for attempt, delay in enumerate(delays, start=1):
            if delay > 0:
                time.sleep(delay)
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(callback_url, json=payload)
                if 200 <= resp.status_code < 300:
                    delivered = True
                    break
                LOGGER.warning(
                    "Webhook 回调失败 (%s/%s): task=%s status=%s",
                    attempt,
                    len(delays),
                    task_id,
                    resp.status_code,
                )
            except Exception as exc:
                LOGGER.warning(
                    "Webhook 回调异常 (%s/%s): task=%s err=%s",
                    attempt,
                    len(delays),
                    task_id,
                    exc,
                )

        with self._lock:
            rec = self._tasks.get(task_id)
            if rec is not None:
                rec.callback_status = "DELIVERED" if delivered else "FAILED"
