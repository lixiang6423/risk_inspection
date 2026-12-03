"""规则引擎入口。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..config import AppConfig
from ..models import (
    DataQualityDetail,
    DataQualityIssue,
    ProgressCallback,
    ProjectRecord,
    RiskAlert,
    SmallPurchaseRecord,
)
from ..naming import NameExtractor
from ..semantic import SemanticMatcher
from .fragmented_purchase import analyze_fragmented_purchases
from .should_tender import analyze_should_tender


@dataclass
class RuleResult:
    alerts: list[RiskAlert] = field(default_factory=list)
    groups: list[dict[str, Any]] = field(default_factory=list)
    issues: list[DataQualityIssue] = field(default_factory=list)
    details: list[DataQualityDetail] = field(default_factory=list)
    project_ledger_alerts: int = 0
    fragmented_alerts: int = 0


class RuleEngine:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.extractor = NameExtractor(config.naming)
        self.matcher = SemanticMatcher(config.semantic)

    def analyze(
        self,
        project_records: list[ProjectRecord],
        small_purchase_records: list[SmallPurchaseRecord],
        supplier_code_map: dict[str, str] | None = None,
        project_deduplicated: bool = False,
        details_out: list[DataQualityDetail] | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> RuleResult:
        rule_details: list[DataQualityDetail] = []
        should_tender_alerts, should_tender_issues = analyze_should_tender(
            project_records,
            self.config.should_tender,
            deduplicate=not project_deduplicated,
            details_out=rule_details,
        )
        if on_progress is not None:
            on_progress(
                "SHOULD_TENDER",
                45,
                f"应招未招规则检测完成（命中 {len(should_tender_alerts)} 条）",
                {"should_tender_alerts": len(should_tender_alerts)},
            )
        fragmented_alerts, groups, fragmented_issues = analyze_fragmented_purchases(
            small_purchase_records,
            self.config.fragmented,
            self.extractor,
            matcher=self.matcher,
            supplier_code_map=supplier_code_map,
            details_out=rule_details,
            on_progress=on_progress,
        )
        if details_out is not None:
            details_out.extend(rule_details)
        return RuleResult(
            alerts=[*should_tender_alerts, *fragmented_alerts],
            groups=groups,
            issues=[*should_tender_issues, *fragmented_issues],
            details=rule_details,
            project_ledger_alerts=len(should_tender_alerts),
            fragmented_alerts=len(fragmented_alerts),
        )
