"""指标聚合：按月度/年度、单位输出 5 项指标。"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from .cleaning import to_wan
from .models import DataQualityIssue, IndicatorValue, ProjectRecord, RiskAlert, SmallPurchaseRecord

INDICATOR_NAMES = {
    "SHOULD_TENDER_PROJECT_COUNT": "规避招标风险项目数",
    "SHOULD_TENDER_AMOUNT_WAN": "规避招标风险项目金额",
    "FRAGMENTED_PROJECT_COUNT": "疑点零星采购项目数",
    "FRAGMENTED_AMOUNT_WAN": "疑点零星采购项目金额",
    "FRAGMENTED_AMOUNT_RATIO": "疑点零星采购项目总金额占比",
}

INDICATOR_ORDER = {
    "SHOULD_TENDER_PROJECT_COUNT": 0,
    "SHOULD_TENDER_AMOUNT_WAN": 1,
    "FRAGMENTED_PROJECT_COUNT": 2,
    "FRAGMENTED_AMOUNT_WAN": 3,
    "FRAGMENTED_AMOUNT_RATIO": 4,
}

TOTAL_KEY = "__TOTAL__"
TOTAL_LABEL = "合计"


def _ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator == 0:
        return Decimal("0.00")
    return (numerator / denominator * Decimal(100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def _periods(value: datetime) -> list[tuple[str, str]]:
    return [("MONTH", value.strftime("%Y-%m")), ("YEAR", str(value.year))]


def _indicator(
    code: str,
    period_type: str,
    period_key: str,
    unit: str,
    value: Decimal,
    value_unit: str,
    numerator: Decimal | None = None,
    denominator: Decimal | None = None,
) -> IndicatorValue:
    return IndicatorValue(
        indicator_code=code,
        indicator_name=INDICATOR_NAMES[code],
        period_type=period_type,
        period_key=period_key,
        unit=TOTAL_LABEL if unit == TOTAL_KEY else unit,
        value=value,
        value_unit=value_unit,
        numerator=numerator,
        denominator=denominator,
    )


def _build_should_tender(
    alerts: list[RiskAlert], project_records: list[ProjectRecord] | None = None
) -> list[IndicatorValue]:
    groups: dict[tuple[str, str, str], dict[str, object]] = {}

    def ensure(period_type: str, period_key: str, unit: str) -> dict[str, object]:
        key = (period_type, period_key, unit)
        return groups.setdefault(key, {"count": 0, "amount": Decimal(0)})

    def add(period_type: str, period_key: str, unit: str, amount: Decimal) -> None:
        item = ensure(period_type, period_key, unit)
        item["count"] = int(item["count"]) + 1
        item["amount"] = Decimal(item["amount"]) + amount

    for record in project_records or []:
        if record.announcement_time is None or record.budget_amount is None:
            continue
        unit = record.unit or "未知单位"
        for period_type, period_key in _periods(record.announcement_time):
            ensure(period_type, period_key, unit)
            ensure(period_type, period_key, TOTAL_KEY)

    for alert in alerts:
        amount = alert.budget_amount or Decimal(0)
        for period_type, period_key in _periods(alert.business_date):
            add(period_type, period_key, alert.unit, amount)
            add(period_type, period_key, TOTAL_KEY, amount)

    indicators: list[IndicatorValue] = []
    for (period_type, period_key, unit), item in groups.items():
        count = int(item["count"])
        amount = Decimal(item["amount"])
        indicators.append(
            _indicator(
                "SHOULD_TENDER_PROJECT_COUNT",
                period_type,
                period_key,
                unit,
                Decimal(count),
                "个",
            )
        )
        indicators.append(
            _indicator(
                "SHOULD_TENDER_AMOUNT_WAN",
                period_type,
                period_key,
                unit,
                to_wan(amount),
                "万元",
                numerator=amount,
            )
        )
    return indicators


def _build_fragmented(
    alerts: list[RiskAlert],
    records: list[SmallPurchaseRecord],
    project_records: list[ProjectRecord] | None = None,
    issues_out: list[DataQualityIssue] | None = None,
) -> list[IndicatorValue]:
    if not records and not alerts:
        return []

    alert_groups: dict[tuple[str, str, str], dict[str, object]] = {}

    def add_alert(period_type: str, period_key: str, unit: str, amount: Decimal) -> None:
        key = (period_type, period_key, unit)
        item = alert_groups.setdefault(key, {"count": 0, "amount": Decimal(0)})
        item["count"] = int(item["count"]) + 1
        item["amount"] = Decimal(item["amount"]) + amount

    for alert in alerts:
        amount = alert.budget_amount or Decimal(0)
        for period_type, period_key in _periods(alert.business_date):
            add_alert(period_type, period_key, alert.unit, amount)
            add_alert(period_type, period_key, TOTAL_KEY, amount)

    denominators: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    for record in records:
        if record.notice_time is None:
            continue
        amount = record.budget_amount or Decimal(0)
        unit = record.unit or "未知单位"
        for period_type, period_key in _periods(record.notice_time):
            denominators[(period_type, period_key, unit)] += amount
            denominators[(period_type, period_key, TOTAL_KEY)] += amount

    for record in project_records or []:
        if record.announcement_time is None or record.budget_amount is None:
            continue
        amount = record.budget_amount
        unit = record.unit or "未知单位"
        for period_type, period_key in _periods(record.announcement_time):
            denominators[(period_type, period_key, unit)] += amount
            denominators[(period_type, period_key, TOTAL_KEY)] += amount

    all_keys = sorted(set(alert_groups.keys()) | set(denominators.keys()))
    zero_denom_samples: list[str] = []
    indicators: list[IndicatorValue] = []
    for key in all_keys:
        period_type, period_key, unit = key
        item = alert_groups.get(key, {"count": 0, "amount": Decimal(0)})
        count = int(item["count"])
        amount = Decimal(item["amount"])
        denominator = denominators.get(key, Decimal(0))
        if amount > 0 and denominator == 0:
            display_unit = TOTAL_LABEL if unit == TOTAL_KEY else unit
            zero_denom_samples.append(f"{period_key}|{display_unit}")
        indicators.append(
            _indicator(
                "FRAGMENTED_PROJECT_COUNT",
                period_type,
                period_key,
                unit,
                Decimal(count),
                "个",
            )
        )
        indicators.append(
            _indicator(
                "FRAGMENTED_AMOUNT_WAN",
                period_type,
                period_key,
                unit,
                to_wan(amount),
                "万元",
                numerator=amount,
            )
        )
        indicators.append(
            _indicator(
                "FRAGMENTED_AMOUNT_RATIO",
                period_type,
                period_key,
                unit,
                _ratio(amount, denominator),
                "%",
                numerator=amount,
                denominator=denominator,
            )
        )
    if issues_out is not None and zero_denom_samples:
        issues_out.append(
            DataQualityIssue(
                source="指标汇总",
                reason="占比分母为0，占比按0.00%输出",
                count=len(zero_denom_samples),
                samples=zero_denom_samples[:10],
                issue_type="数据异常",
            )
        )
    return indicators


def build_indicators(
    should_tender_alerts: list[RiskAlert],
    fragmented_alerts: list[RiskAlert],
    small_purchase_records: list[SmallPurchaseRecord],
    project_records: list[ProjectRecord] | None = None,
    issues_out: list[DataQualityIssue] | None = None,
) -> list[IndicatorValue]:
    indicators = [
        *_build_should_tender(should_tender_alerts, project_records),
        *_build_fragmented(
            fragmented_alerts,
            small_purchase_records,
            project_records,
            issues_out=issues_out,
        ),
    ]
    indicators.sort(
        key=lambda item: (
            item.period_type != "MONTH",
            item.period_key,
            item.unit == TOTAL_LABEL,
            item.unit,
            INDICATOR_ORDER.get(item.indicator_code, 99),
        )
    )
    return indicators
