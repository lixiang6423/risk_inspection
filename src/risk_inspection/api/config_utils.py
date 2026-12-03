"""API 公共配置与参数校验工具。"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from ..config import AppConfig, ConfigError, config_from_dict
from .schemas import ApiError

_SENSITIVE_KEYS = frozenset({"api_key", "secret", "token", "password"})


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """深度合并两个字典，不修改入参。"""

    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def parse_config_override_str(raw: str | None) -> dict[str, Any] | None:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ApiError(400, 40002, f"config_override 不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ApiError(400, 40002, "config_override 必须是 JSON 对象")
    return parsed


def build_effective_config(
    base_config: AppConfig,
    *,
    use_semantic: bool | None = None,
    config_override: dict[str, Any] | None = None,
) -> AppConfig:
    raw = copy.deepcopy(base_config.raw)
    if config_override:
        raw = deep_merge(raw, config_override)
    if use_semantic is not None:
        semantic = raw.setdefault("semantic", {})
        if not isinstance(semantic, dict):
            raise ApiError(400, 40002, "配置 semantic 必须是对象")
        if use_semantic:
            if not semantic.get("provider") or semantic.get("provider") == "disabled":
                semantic["provider"] = "local_onnx"
        else:
            semantic["provider"] = "disabled"
    try:
        return config_from_dict(raw)
    except ConfigError as exc:
        raise ApiError(400, 40002, str(exc)) from exc


def validate_period(period: str | None) -> str | None:
    if period is None:
        return None
    cleaned = period.strip()
    if not cleaned:
        return None
    if re.fullmatch(r"\d{4}", cleaned):
        return cleaned
    if re.fullmatch(r"\d{4}-\d{2}", cleaned):
        month = int(cleaned.split("-")[1])
        if 1 <= month <= 12:
            return cleaned
        raise ApiError(400, 40001, "period 月份必须在 01~12 之间")
    raise ApiError(400, 40001, "period 格式应为 YYYY 或 YYYY-MM")


def validate_callback_url(callback_url: str | None) -> str | None:
    if callback_url is None:
        return None
    cleaned = callback_url.strip()
    if not cleaned:
        return None
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        raise ApiError(400, 40001, "callback_url 必须以 http:// 或 https:// 开头")
    return cleaned


def sanitize_config_dict(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key.lower() in _SENSITIVE_KEYS and value:
            out[key] = "***"
        elif isinstance(value, dict):
            out[key] = sanitize_config_dict(value)
        else:
            out[key] = copy.deepcopy(value)
    return out
