"""FastAPI 应用工厂：装配路由、CORS、全局异常处理与生命周期管理。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from ..config import AppConfig, ConfigError, load_config
from ..sources.base import DataSourceError
from .routers import results, system, tasks
from .schemas import ApiError
from .task_manager import TaskManager
from .uploads import UploadSlotStore

LOGGER = logging.getLogger("risk_inspection.api")
STATIC_DIR = Path(__file__).with_name("static")


def create_app(
    *,
    config_path: str | Path | None = None,
    base_config: AppConfig | None = None,
    upload_dir: str | Path = "output/uploads",
    max_workers: int = 2,
    ttl_seconds: int = 1800,
    max_cached_tasks: int = 20,
    cors_origins: Sequence[str] | None = None,
) -> FastAPI:
    """创建无落库、纯内存计算组件 FastAPI 实例。"""

    loaded_config = base_config if base_config is not None else load_config(config_path)
    upload_store = UploadSlotStore(upload_dir)
    task_manager = TaskManager(
        max_workers=max_workers,
        ttl_seconds=ttl_seconds,
        max_cached_tasks=max_cached_tasks,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            app.state.task_manager.shutdown()

    app = FastAPI(
        title="采购风险巡查计算组件 API",
        version="0.1.0",
        description="供上游业务后端调用的无落库采购风险计算组件：上传 Excel 触发分析、查询实时进度、拉取结构化结果或导出报告。",
        lifespan=lifespan,
    )
    app.state.base_config = loaded_config
    app.state.upload_store = upload_store
    app.state.task_manager = task_manager

    origins = list(cors_origins) if cors_origins else ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ApiError)
    async def handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": exc.code,
                "message": exc.message,
                "data": exc.detail,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "code": 40001,
                "message": "请求参数校验失败",
                "data": exc.errors(),
            },
        )

    @app.exception_handler(ConfigError)
    async def handle_config_error(_: Request, exc: ConfigError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"code": 40002, "message": str(exc), "data": None},
        )

    @app.exception_handler(DataSourceError)
    async def handle_datasource_error(
        _: Request, exc: DataSourceError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"code": 40002, "message": str(exc), "data": None},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        LOGGER.exception("未捕获服务端异常：%s", exc)
        return JSONResponse(
            status_code=500,
            content={
                "code": 50000,
                "message": f"服务端内部异常：{exc}",
                "data": None,
            },
        )

    app.include_router(system.router)
    app.include_router(tasks.router)
    app.include_router(results.router)

    if STATIC_DIR.is_dir():
        app.mount("/ui", StaticFiles(directory=STATIC_DIR, html=True), name="ui")

        @app.get("/", include_in_schema=False)
        def root_redirect() -> RedirectResponse:
            return RedirectResponse("/ui/", status_code=307)

    return app
