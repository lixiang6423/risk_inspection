"""配置加载。所有业务阈值、状态、词典和列映射都放在 JSON 中，便于现场调整。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).with_name("default_config.json")

_REQUIRED_COLUMN_KEYS = {
    "project_ledger": (
        "unit",
        "project_name",
        "project_id",
        "category",
        "status",
        "procurement_method",
        "budget_amount",
        "announcement_time",
    ),
    "small_purchase": (
        "unit",
        "project_name",
        "project_id",
        "category",
        "budget_amount",
        "supplier_name",
        "supplier_code",
        "deal_amount",
        "notice_time",
        "result_time",
        "status",
    ),
}
_ALLOWED_FALLBACK_DATE_COLUMNS = {"result_time", "notice_time"}
_ALLOWED_SEMANTIC_PROVIDERS = {"disabled", "tfidf", "openai_api", "local_onnx"}


@dataclass
class ColumnMapping:
    """Excel 列映射。header_row 为 1-based 行号。"""

    sheet_name: str
    header_row: int
    columns: dict[str, str]
    optional_columns: dict[str, str] = field(default_factory=dict)


@dataclass
class ShouldTenderConfig:
    statuses: set[str]
    methods: set[str]
    thresholds: dict[str, Decimal]
    exclude_methods: set[str]


@dataclass
class FragmentedPurchaseConfig:
    window_months: int
    threshold: Decimal
    similarity_threshold: float
    min_deal_amount: Decimal
    exclude_statuses: set[str]
    test_name_patterns: list[re.Pattern]
    date_fallback: bool
    date_fallback_column: str


@dataclass
class NamingConfig:
    boilerplate_prefixes: list[str]
    boilerplate_suffixes: list[str]
    keywords: dict[str, list[str]]
    synonyms: dict[str, str]


@dataclass
class SemanticConfig:
    provider: str = "disabled"
    model: str = "BAAI/bge-small-zh-v1.5"
    api_base: str = ""
    api_key_env: str = "EMBEDDING_API_KEY"
    timeout_seconds: float = 30.0
    batch_size: int = 64
    cache_path: str = "output/embedding_cache.db"
    enable_r1_clustering: bool = True
    enable_r2_clustering: bool = True
    enable_r3_semantic: bool = True
    prototype_threshold_service: float = 0.80
    prototype_threshold_goods: float = 0.84
    cluster_threshold_service: float = 0.88
    cluster_threshold_r3: float = 0.60
    r3_boost_delta: float = 0.08
    r3_boost_min_sim: float = 0.60
    r3_boost_terms: list[str] = field(default_factory=list)
    prototypes: dict[str, dict[str, list[str]]] = field(default_factory=dict)


@dataclass
class AppConfig:
    should_tender: ShouldTenderConfig
    fragmented: FragmentedPurchaseConfig
    naming: NamingConfig
    columns: dict[str, ColumnMapping]
    semantic: SemanticConfig = field(default_factory=SemanticConfig)
    raw: dict[str, Any] = field(default_factory=dict)


class ConfigError(ValueError):
    """配置缺失或格式错误。"""


def _require(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise ConfigError(f"配置 {where} 缺少必填项：{key}")
    return data[key]


def _parse_decimal_value(value: Any, where: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ConfigError(f"配置 {where} 不是合法数值：{value}") from exc


def _parse_int_value(value: Any, where: str, minimum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"配置 {where} 不是合法整数：{value}") from exc
    if minimum is not None and parsed < minimum:
        raise ConfigError(f"配置 {where} 不能小于 {minimum}：{parsed}")
    return parsed


def _parse_float_value(
    value: Any, where: str, minimum: float | None = None, maximum: float | None = None
) -> float:
    try:
        parsed = float(value)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"配置 {where} 不是合法浮点数：{value}") from exc
    if minimum is not None and parsed < minimum:
        raise ConfigError(f"配置 {where} 不能小于 {minimum}：{parsed}")
    if maximum is not None and parsed > maximum:
        raise ConfigError(f"配置 {where} 不能大于 {maximum}：{parsed}")
    return parsed


def _compile_patterns(items: list[Any], where: str) -> list[re.Pattern]:
    patterns: list[re.Pattern] = []
    for item in items:
        try:
            patterns.append(re.compile(str(item), re.IGNORECASE))
        except re.error as exc:
            raise ConfigError(f"{where} 正则无效：{item}（{exc}）") from exc
    return patterns


def _parse_columns(data: dict[str, Any]) -> dict[str, ColumnMapping]:
    columns: dict[str, ColumnMapping] = {}
    for name in ("project_ledger", "small_purchase"):
        raw = data.get(name)
        if raw is None or not isinstance(raw, dict):
            raise ConfigError(f"配置 columns 缺少 {name}")
        mapping = _require(raw, "columns", f"columns.{name}")
        if not isinstance(mapping, dict) or not mapping:
            raise ConfigError(f"配置 columns.{name}.columns 必须是非空对象")
        missing_keys = [
            key for key in _REQUIRED_COLUMN_KEYS[name] if not str(mapping.get(key, "")).strip()
        ]
        if missing_keys:
            raise ConfigError(
                f"配置 columns.{name}.columns 缺少必需逻辑列：{'、'.join(missing_keys)}"
            )
        optional_raw = raw.get("optional_columns", {})
        if optional_raw is None:
            optional_raw = {}
        if not isinstance(optional_raw, dict):
            raise ConfigError(f"配置 columns.{name}.optional_columns 必须是对象")
        header_row = _parse_int_value(
            raw.get("header_row", 1), f"columns.{name}.header_row", minimum=1
        )
        columns[name] = ColumnMapping(
            sheet_name=str(raw.get("sheet_name", "")),
            header_row=header_row,
            columns={str(k): str(v) for k, v in mapping.items()},
            optional_columns={str(k): str(v) for k, v in optional_raw.items()},
        )
    return columns


def _parse_semantic(raw: Any) -> SemanticConfig:
    if raw is None:
        return SemanticConfig()
    if not isinstance(raw, dict):
        raise ConfigError("配置 semantic 必须是对象")
    provider = str(raw.get("provider", "disabled")).strip()
    if provider not in _ALLOWED_SEMANTIC_PROVIDERS:
        raise ConfigError(
            f"配置 semantic.provider 无效：{provider}，可选值为 {sorted(_ALLOWED_SEMANTIC_PROVIDERS)}"
        )
    prototypes_raw = raw.get("prototypes", {})
    if not isinstance(prototypes_raw, dict):
        raise ConfigError("配置 semantic.prototypes 必须是对象")
    prototypes: dict[str, dict[str, list[str]]] = {}
    for cat, mapping in prototypes_raw.items():
        if not isinstance(mapping, dict):
            raise ConfigError(f"配置 semantic.prototypes.{cat} 必须是对象")
        prototypes[str(cat)] = {
            str(label): [str(p) for p in phrases]
            for label, phrases in mapping.items()
            if isinstance(phrases, list)
        }
    return SemanticConfig(
        provider=provider,
        model=str(raw.get("model", "BAAI/bge-small-zh-v1.5")),
        api_base=str(raw.get("api_base", "")),
        api_key_env=str(raw.get("api_key_env", "EMBEDDING_API_KEY")),
        timeout_seconds=_parse_float_value(
            raw.get("timeout_seconds", 30.0), "semantic.timeout_seconds", minimum=0.1
        ),
        batch_size=_parse_int_value(
            raw.get("batch_size", 64), "semantic.batch_size", minimum=1
        ),
        cache_path=str(raw.get("cache_path", "output/embedding_cache.db")),
        enable_r1_clustering=bool(raw.get("enable_r1_clustering", True)),
        enable_r2_clustering=bool(raw.get("enable_r2_clustering", True)),
        enable_r3_semantic=bool(raw.get("enable_r3_semantic", True)),
        prototype_threshold_service=_parse_float_value(
            raw.get("prototype_threshold_service", 0.80),
            "semantic.prototype_threshold_service",
            minimum=0.0,
            maximum=1.0,
        ),
        prototype_threshold_goods=_parse_float_value(
            raw.get("prototype_threshold_goods", 0.84),
            "semantic.prototype_threshold_goods",
            minimum=0.0,
            maximum=1.0,
        ),
        cluster_threshold_service=_parse_float_value(
            raw.get("cluster_threshold_service", 0.88),
            "semantic.cluster_threshold_service",
            minimum=0.0,
            maximum=1.0,
        ),
        cluster_threshold_r3=_parse_float_value(
            raw.get("cluster_threshold_r3", 0.60),
            "semantic.cluster_threshold_r3",
            minimum=0.0,
            maximum=1.0,
        ),
        r3_boost_delta=_parse_float_value(
            raw.get("r3_boost_delta", 0.08),
            "semantic.r3_boost_delta",
            minimum=0.0,
            maximum=0.5,
        ),
        r3_boost_min_sim=_parse_float_value(
            raw.get("r3_boost_min_sim", 0.60),
            "semantic.r3_boost_min_sim",
            minimum=0.0,
            maximum=1.0,
        ),
        r3_boost_terms=[str(x) for x in raw.get("r3_boost_terms", []) if str(x).strip()],
        prototypes=prototypes,
    )


def config_from_dict(data: dict[str, Any]) -> AppConfig:
    """从已解析的 JSON 对象构造配置。"""

    should = _require(data, "should_tender", "根配置")
    fragmented = _require(data, "fragmented_purchase", "根配置")
    naming = _require(data, "naming", "根配置")
    columns = _require(data, "columns", "根配置")

    thresholds_raw = _require(should, "thresholds", "should_tender")
    if not isinstance(thresholds_raw, dict) or not thresholds_raw:
        raise ConfigError("配置 should_tender.thresholds 必须是非空对象")

    patterns = _compile_patterns(
        list(fragmented.get("test_name_patterns", [])),
        "fragmented_purchase.test_name_patterns",
    )
    prefix_list = [str(x) for x in naming.get("boilerplate_prefixes", [])]
    _compile_patterns(prefix_list, "naming.boilerplate_prefixes")

    fallback_col = str(fragmented.get("date_fallback_column", "result_time"))
    if fallback_col not in _ALLOWED_FALLBACK_DATE_COLUMNS:
        raise ConfigError(
            f"配置 fragmented_purchase.date_fallback_column 无效：{fallback_col}"
        )

    return AppConfig(
        should_tender=ShouldTenderConfig(
            statuses={str(x) for x in _require(should, "statuses", "should_tender")},
            methods={str(x) for x in _require(should, "methods", "should_tender")},
            thresholds={
                str(k): _parse_decimal_value(v, f"should_tender.thresholds.{k}")
                for k, v in thresholds_raw.items()
            },
            exclude_methods={str(x) for x in should.get("exclude_methods", [])},
        ),
        fragmented=FragmentedPurchaseConfig(
            window_months=_parse_int_value(
                fragmented.get("window_months", 6),
                "fragmented_purchase.window_months",
                minimum=1,
            ),
            threshold=_parse_decimal_value(
                _require(fragmented, "threshold", "fragmented_purchase"),
                "fragmented_purchase.threshold",
            ),
            similarity_threshold=_parse_float_value(
                fragmented.get("similarity_threshold", 0.6),
                "fragmented_purchase.similarity_threshold",
                minimum=0.0,
                maximum=1.0,
            ),
            min_deal_amount=_parse_decimal_value(
                fragmented.get("min_deal_amount", 1),
                "fragmented_purchase.min_deal_amount",
            ),
            exclude_statuses={str(x) for x in fragmented.get("exclude_statuses", [])},
            test_name_patterns=patterns,
            date_fallback=bool(fragmented.get("date_fallback", False)),
            date_fallback_column=fallback_col,
        ),
        naming=NamingConfig(
            boilerplate_prefixes=prefix_list,
            boilerplate_suffixes=[str(x) for x in naming.get("boilerplate_suffixes", [])],
            keywords={
                str(k): [str(x) for x in v]
                for k, v in naming.get("keywords", {}).items()
            },
            synonyms={str(k): str(v) for k, v in naming.get("synonyms", {}).items()},
        ),
        columns=_parse_columns(columns),
        semantic=_parse_semantic(data.get("semantic")),
        raw=data,
    )


def load_config(path: str | Path | None = None) -> AppConfig:
    """加载配置。

    未显式指定路径时，优先使用工作目录下的 config/rules.json，
    不存在则使用包内默认配置。
    """

    if path is None:
        candidate = Path.cwd() / "config" / "rules.json"
        config_path = candidate if candidate.exists() else DEFAULT_CONFIG_PATH
    else:
        config_path = Path(path)

    if not config_path.exists():
        raise ConfigError(f"配置文件不存在：{config_path}")

    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON：{config_path}（{exc}）") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件根节点必须是对象：{config_path}")
    return config_from_dict(data)
