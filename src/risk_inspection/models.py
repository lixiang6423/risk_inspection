"""领域模型。金额统一使用 Decimal，日期统一使用 datetime。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable

ProgressCallback = Callable[[str, int, str, dict[str, Any] | None], None]


@dataclass
class ProjectRecord:
    """项目台账记录（应招未招数据源）。"""

    unit: str
    project_name: str
    project_id: str
    category: str
    status: str
    procurement_method: str
    budget_amount: Decimal | None
    announcement_time: datetime | None
    parent_project_id: str = ""
    row_number: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SmallPurchaseRecord:
    """零星采购明细记录（疑点零星采购数据源）。"""

    unit: str
    project_name: str
    project_id: str
    category: str
    budget_amount: Decimal | None
    supplier_name: str
    supplier_code: str
    deal_amount: Decimal | None
    notice_time: datetime | None
    status: str
    result_time: datetime | None = None
    quote_mode: str = ""
    discount_rate: Decimal | None = None
    item_name: str = ""
    row_number: int = 0
    extracted_name: str = ""
    canonical_name: str = ""
    item_group: str = ""
    match_method: str = ""
    match_score: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class RiskAlert:
    """项目级预警。"""

    alert_key: str
    alert_type: str
    rule_code: str
    sub_rule: str
    period_type: str
    period_key: str
    business_date: datetime
    unit: str
    unit_type: str
    project_id: str
    project_name: str
    category: str
    supplier_name: str = ""
    supplier_code: str = ""
    budget_amount: Decimal | None = None
    deal_amount: Decimal | None = None
    risk_description: str = ""
    matched_rules: str = ""
    group_key: str = ""
    group_id: str = ""
    window_start: datetime | None = None
    window_end: datetime | None = None
    window_total: Decimal | None = None
    window_project_count: int = 0
    related_project_ids: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    severity: str = "中"
    status: str = "待核实"


@dataclass
class IndicatorValue:
    """指标快照。"""

    indicator_code: str
    indicator_name: str
    period_type: str
    period_key: str
    unit: str
    value: Decimal
    value_unit: str
    numerator: Decimal | None = None
    denominator: Decimal | None = None


@dataclass
class DataQualityIssue:
    """数据质量问题聚合。"""

    source: str
    reason: str
    count: int = 0
    detail: str = ""
    samples: list[str] = field(default_factory=list)
    issue_type: str = "数据异常"


@dataclass
class DataQualityDetail:
    """数据质量问题行级明细。"""

    source: str
    row_number: int
    project_id: str
    project_name: str
    unit: str
    status: str
    issue_type: str
    reason: str
    detail: str = ""


@dataclass
class RunMeta:
    """单次分析运行信息。"""

    run_id: str
    started_at: datetime
    finished_at: datetime | None = None
    status: str = "RUNNING"
    source_files: dict[str, str] = field(default_factory=dict)
    total_rows: dict[str, int] = field(default_factory=dict)
    valid_rows: dict[str, int] = field(default_factory=dict)
    alert_count: int = 0
    project_ledger_alert_count: int = 0
    fragmented_alert_count: int = 0
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    error_message: str = ""


@dataclass
class AnalysisResult:
    """一次规则引擎运行的完整结果。"""

    run: RunMeta
    alerts: list[RiskAlert] = field(default_factory=list)
    indicators: list[IndicatorValue] = field(default_factory=list)
    quality: list[DataQualityIssue] = field(default_factory=list)
    quality_details: list[DataQualityDetail] = field(default_factory=list)
    groups: list[dict[str, Any]] = field(default_factory=list)
    name_samples: list[dict[str, Any]] = field(default_factory=list)
