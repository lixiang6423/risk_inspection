"""任务触发、进度轮询、SSE 实时推送与任务释放路由。"""

from __future__ import annotations

import json
import queue
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from ...sources import ExcelDataSource, InMemoryDataSource
from ..config_utils import (
    build_effective_config,
    parse_config_override_str,
    validate_callback_url,
    validate_period,
)
from ..schemas import ApiError, ApiResponse, JsonAnalyzeRequest
from ..serializers import paginate, parse_sections, serialize_result
from ..task_manager import TERMINAL_STATUSES

router = APIRouter(prefix="/api/v1", tags=["tasks"])


def _sync_error_from_record(record: Any) -> ApiError:
    status_code = 400 if record.error_code in {40001, 40002} else 500
    return ApiError(
        status_code,
        record.error_code or 50000,
        record.error_message or "分析执行失败",
        detail=record.to_progress_dict(),
    )


@router.post("/tasks", response_model=ApiResponse, summary="上传 Excel 触发分析")
async def create_excel_task(
    request: Request,
    response: Response,
    project_ledger: Annotated[UploadFile | None, File(description="项目台账 .xlsx")] = None,
    small_purchase: Annotated[UploadFile | None, File(description="零星采购明细 .xlsx")] = None,
    reuse_existing: Annotated[bool, Form(description="未上传侧是否复用已保存的槽位文件")] = False,
    async_mode: Annotated[bool, Form(description="是否异步执行（默认 true）")] = True,
    keep_in_memory: Annotated[bool, Form(description="同步模式下是否保留内存缓存")] = False,
    period: Annotated[str | None, Form(description="筛选期间：YYYY 或 YYYY-MM")] = None,
    unit: Annotated[str | None, Form(description="筛选单位名称")] = None,
    use_semantic: Annotated[bool | None, Form(description="是否启用语义向量模型")] = None,
    config_override: Annotated[str | None, Form(description="配置覆盖 JSON 字符串")] = None,
    callback_url: Annotated[str | None, Form(description="Webhook 回调地址")] = None,
    callback_include_result: Annotated[bool, Form(description="Webhook 是否附带结果")] = False,
    sections: Annotated[str | None, Form(description="同步模式返回字段裁剪")] = None,
) -> ApiResponse:
    state = request.app.state
    upload_store = state.upload_store
    task_manager = state.task_manager

    clean_period = validate_period(period)
    clean_unit = unit.strip() if unit and unit.strip() else None
    clean_cb = validate_callback_url(callback_url)
    override_dict = parse_config_override_str(config_override)
    effective_cfg = build_effective_config(
        state.base_config,
        use_semantic=use_semantic,
        config_override=override_dict,
    )
    selected_sections = parse_sections(sections) if not async_mode else None

    ledger_bytes: bytes | None = None
    ledger_label = ""
    small_bytes: bytes | None = None
    small_label = ""

    if project_ledger is not None and project_ledger.filename:
        raw = await project_ledger.read()
        info = upload_store.save("project_ledger", project_ledger.filename, raw)
        ledger_bytes = raw
        ledger_label = info.original_filename
    elif reuse_existing:
        existing = upload_store.read_bytes("project_ledger")
        if existing is not None:
            ledger_bytes, info = existing
            ledger_label = info.original_filename

    if small_purchase is not None and small_purchase.filename:
        raw = await small_purchase.read()
        info = upload_store.save("small_purchase", small_purchase.filename, raw)
        small_bytes = raw
        small_label = info.original_filename
    elif reuse_existing:
        existing = upload_store.read_bytes("small_purchase")
        if existing is not None:
            small_bytes, info = existing
            small_label = info.original_filename

    if ledger_bytes is None and small_bytes is None:
        raise ApiError(
            400,
            40001,
            "请至少上传 project_ledger 或 small_purchase 之一（或开启 reuse_existing 并确保已有上传文件）",
        )

    source = ExcelDataSource(
        effective_cfg,
        project_ledger_bytes=ledger_bytes,
        small_purchase_bytes=small_bytes,
        project_ledger_label=ledger_label,
        small_purchase_label=small_label,
    )
    source_files = {
        "project_ledger": ledger_label,
        "small_purchase": small_label,
    }

    if async_mode:
        record = task_manager.submit_async(
            config=effective_cfg,
            source=source,
            source_files=source_files,
            period=clean_period,
            unit=clean_unit,
            callback_url=clean_cb,
            callback_include_result=callback_include_result,
        )
        response.status_code = 202
        return ApiResponse(data=record.to_progress_dict())

    record = task_manager.run_sync(
        config=effective_cfg,
        source=source,
        source_files=source_files,
        period=clean_period,
        unit=clean_unit,
        keep_in_memory=keep_in_memory,
        callback_url=clean_cb,
        callback_include_result=callback_include_result,
    )
    if record.status == "FAILED":
        raise _sync_error_from_record(record)

    assert record.result is not None
    payload = record.to_progress_dict()
    payload["result"] = serialize_result(record.result, sections=selected_sections)
    if not keep_in_memory:
        record.result = None
    return ApiResponse(data=payload)


@router.post("/tasks/json", response_model=ApiResponse, summary="直接推送 JSON 台账数组触发分析")
def create_json_task(
    body: JsonAnalyzeRequest,
    request: Request,
    response: Response,
) -> ApiResponse:
    if body.project_ledger is None and body.small_purchase is None:
        raise ApiError(
            400,
            40001,
            "请至少提供 project_ledger 或 small_purchase 数组之一",
        )

    state = request.app.state
    task_manager = state.task_manager
    clean_period = validate_period(body.period)
    clean_unit = body.unit.strip() if body.unit and body.unit.strip() else None
    clean_cb = validate_callback_url(body.callback_url)
    effective_cfg = build_effective_config(
        state.base_config,
        use_semantic=body.use_semantic,
        config_override=body.config_override,
    )
    selected_sections = (
        parse_sections(body.sections) if not body.async_mode else None
    )

    source = InMemoryDataSource(
        effective_cfg,
        project_ledger_rows=body.project_ledger,
        small_purchase_rows=body.small_purchase,
    )
    source_files = {
        "project_ledger": "json:project_ledger" if body.project_ledger is not None else "",
        "small_purchase": "json:small_purchase" if body.small_purchase is not None else "",
    }

    if body.async_mode:
        record = task_manager.submit_async(
            config=effective_cfg,
            source=source,
            source_files=source_files,
            period=clean_period,
            unit=clean_unit,
            callback_url=clean_cb,
            callback_include_result=body.callback_include_result,
        )
        response.status_code = 202
        return ApiResponse(data=record.to_progress_dict())

    record = task_manager.run_sync(
        config=effective_cfg,
        source=source,
        source_files=source_files,
        period=clean_period,
        unit=clean_unit,
        keep_in_memory=body.keep_in_memory,
        callback_url=clean_cb,
        callback_include_result=body.callback_include_result,
    )
    if record.status == "FAILED":
        raise _sync_error_from_record(record)

    assert record.result is not None
    payload = record.to_progress_dict()
    payload["result"] = serialize_result(record.result, sections=selected_sections)
    if not body.keep_in_memory:
        record.result = None
    return ApiResponse(data=payload)


@router.get("/tasks", response_model=ApiResponse, summary="分页列出当前内存中的任务进度")
def list_tasks(
    request: Request,
    status: str | None = Query(default=None, description="QUEUED/RUNNING/SUCCESS/FAILED"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
) -> ApiResponse:
    items = request.app.state.task_manager.list_tasks(status=status)
    return ApiResponse(data=paginate(items, page, page_size))


@router.get("/tasks/{task_id}/progress", response_model=ApiResponse, summary="轮询任务进度与阶段指标")
def get_task_progress(task_id: str, request: Request) -> ApiResponse:
    record = request.app.state.task_manager.get_record(task_id)
    return ApiResponse(data=record.to_progress_dict())


@router.get("/tasks/{task_id}/events", summary="SSE 实时进度推送流")
def stream_task_events(task_id: str, request: Request) -> StreamingResponse:
    task_manager = request.app.state.task_manager
    resolved = task_manager.get_record(task_id)

    def event_stream() -> Iterator[str]:
        with task_manager.subscribe(resolved.task_id) as (_, sub_queue):
            while True:
                try:
                    snapshot = sub_queue.get(timeout=15.0)
                except queue.Empty:
                    yield ": keep-alive\n\n"
                    continue
                is_terminal = snapshot["status"] in TERMINAL_STATUSES
                event_name = "done" if is_terminal else "progress"
                data_json = json.dumps(snapshot, ensure_ascii=False)
                yield f"event: {event_name}\ndata: {data_json}\n\n"
                if is_terminal:
                    return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/tasks/{task_id}", response_model=ApiResponse, summary="释放内存中缓存的任务结果")
def delete_task(task_id: str, request: Request) -> ApiResponse:
    data = request.app.state.task_manager.delete_task(task_id)
    return ApiResponse(data=data)
