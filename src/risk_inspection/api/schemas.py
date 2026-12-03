"""FastAPI 组件的 Pydantic 请求/响应模型与业务异常定义。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ApiError(Exception):
    """统一业务异常，映射到标准 JSON 错误信封。"""

    def __init__(
        self,
        status_code: int,
        code: int,
        message: str,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail


class ApiResponse(BaseModel):
    """统一 JSON 响应信封。"""

    code: int = 0
    message: str = "ok"
    data: Any = None


class JsonAnalyzeRequest(BaseModel):
    """直接推送 JSON 台账数组触发分析的请求体。"""

    project_ledger: list[dict[str, Any]] | None = Field(
        default=None, description="项目台账记录数组"
    )
    small_purchase: list[dict[str, Any]] | None = Field(
        default=None, description="零星采购明细记录数组"
    )
    async_mode: bool = Field(default=False, description="是否异步执行（默认同步）")
    keep_in_memory: bool = Field(
        default=False, description="同步模式下是否在响应后继续保留内存缓存"
    )
    period: str | None = Field(
        default=None, description="筛选期间：YYYY 或 YYYY-MM"
    )
    unit: str | None = Field(default=None, description="筛选单位名称")
    use_semantic: bool | None = Field(
        default=None, description="是否启用语义向量模型，不传则沿用服务端配置"
    )
    config_override: dict[str, Any] | None = Field(
        default=None, description="临时覆盖规则配置片段"
    )
    callback_url: str | None = Field(
        default=None, description="任务终态 Webhook 回调 URL"
    )
    callback_include_result: bool = Field(
        default=False, description="Webhook 回调体是否直接附带完整结果"
    )
    sections: str | None = Field(
        default=None,
        description="同步返回裁剪段，逗号分隔：summary,indicators,alerts,groups,quality,quality_details,name_samples",
    )


class ConfigValidateRequest(BaseModel):
    """规则配置校验请求体。"""

    config: dict[str, Any] = Field(description="待校验的配置对象或局部覆盖片段")
