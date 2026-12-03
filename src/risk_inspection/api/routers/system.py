"""系统健康检查、上传槽位查询与规则配置路由。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from ...config import ConfigError
from ..config_utils import (
    build_effective_config,
    sanitize_config_dict,
)
from ..schemas import ApiResponse, ConfigValidateRequest

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health", response_model=ApiResponse, summary="组件探活与运行状态检查")
def health(request: Request) -> ApiResponse:
    state = request.app.state
    task_stats = state.task_manager.stats()
    slots = state.upload_store.list_slots()
    cfg = state.base_config
    return ApiResponse(
        data={
            "status": "ok",
            "active_tasks": task_stats["active_tasks"],
            "cached_tasks": task_stats["cached_tasks"],
            "ttl_seconds": task_stats["ttl_seconds"],
            "upload_dir": str(state.upload_store.upload_dir),
            "uploads": slots,
            "semantic_provider": cfg.semantic.provider,
            "semantic_model": cfg.semantic.model,
        }
    )


@router.get("/uploads", response_model=ApiResponse, summary="查看当前保存的上传 Excel 槽位")
def get_uploads(request: Request) -> ApiResponse:
    store = request.app.state.upload_store
    return ApiResponse(
        data={
            "upload_dir": str(store.upload_dir),
            "slots": store.list_slots(),
        }
    )


@router.get("/config", response_model=ApiResponse, summary="获取当前服务端生效的默认规则配置")
def get_config(request: Request) -> ApiResponse:
    cfg = request.app.state.base_config
    return ApiResponse(data=sanitize_config_dict(cfg.raw))


@router.post("/config/validate", response_model=ApiResponse, summary="校验规则配置片段（不落盘）")
def validate_config(body: ConfigValidateRequest, request: Request) -> ApiResponse:
    base_cfg = request.app.state.base_config
    try:
        effective = build_effective_config(base_cfg, config_override=body.config)
        return ApiResponse(
            data={
                "valid": True,
                "errors": [],
                "merged_config": sanitize_config_dict(effective.raw),
            }
        )
    except ConfigError as exc:  # pragma: no cover - build_effective_config 已转 ApiError
        return ApiResponse(data={"valid": False, "errors": [str(exc)], "merged_config": None})
