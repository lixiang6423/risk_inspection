"""数据清洗与通用转换。"""

from __future__ import annotations

import calendar
import math
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from .config import FragmentedPurchaseConfig, ShouldTenderConfig
from .models import (
    DataQualityDetail,
    DataQualityIssue,
    ProjectRecord,
    SmallPurchaseRecord,
)

_EMPTY_VALUES = {"", "-", "--", "—", "–", "/", "nan", "none", "null", "无", "n/a"}
_EXCEL_EPOCH = datetime(1899, 12, 30)


def to_wan(amount: Decimal) -> Decimal:
    """元转万元，统一四舍五入保留两位小数。"""

    return (amount / Decimal(10000)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_text(value: object) -> str:
    """统一编码、全角/半角、空白。"""

    if value is None:
        return ""
    text = str(value)
    text = text.replace("\ufeff", "").replace("\u3000", " ").replace("\xa0", " ")
    text = unicodedata.normalize("NFKC", text)
    return text.strip()


def parse_decimal(value: object) -> Decimal | None:
    """解析金额。支持千分位、货币符号、元/万元/亿元后缀。"""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return Decimal(str(value))

    text = normalize_text(value)
    if text.lower() in _EMPTY_VALUES:
        return None
    text = text.replace(",", "").replace("，", "").replace("￥", "").replace("¥", "")
    text = text.replace(" ", "")

    multiplier = Decimal(1)
    if "亿元" in text or "亿" in text:
        multiplier = Decimal(100000000)
        text = text.replace("亿元", "").replace("亿", "")
    elif "万元" in text or "万" in text:
        multiplier = Decimal(10000)
        text = text.replace("万元", "").replace("万", "")
    text = text.replace("元", "")

    if not text:
        return None
    try:
        result = Decimal(text) * multiplier
    except InvalidOperation:
        return None
    if not result.is_finite():
        return None
    return result


def parse_datetime(value: object) -> datetime | None:
    """解析日期时间。支持 Excel 序列号、常见日期格式和中文日期。"""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)):
        number = float(value)
        if 20000 <= number <= 80000:
            return _EXCEL_EPOCH + timedelta(days=number)
        return None

    text = normalize_text(value)
    if not text or text.lower() in {"nan", "nat", "none", "null"}:
        return None
    text = text.replace("T", " ").replace("年", "-").replace("月", "-").replace("日", "")
    text = re.sub(r"\s+", " ", text).strip()

    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d",
        "%Y%m%d",
        "%Y-%m",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue

    match = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        time_match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
        hour = int(time_match.group(1)) if time_match else 0
        minute = int(time_match.group(2)) if time_match else 0
        second = int(time_match.group(3)) if time_match and time_match.group(3) else 0
        try:
            return datetime(year, month, day, hour, minute, second)
        except ValueError:
            return None

    match = re.search(r"(\d{4})[-/.](\d{1,2})", text)
    if match:
        year, month = (int(part) for part in match.groups())
        try:
            return datetime(year, month, 1)
        except ValueError:
            return None
    return None


def add_months(value: datetime, months: int) -> datetime:
    """按自然月加月份；日期超出目标月天数时取月末。"""

    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def normalize_category(value: object) -> str:
    text = normalize_text(value)
    if not text:
        return ""
    categories = ("货物", "工程", "服务")
    if text in categories:
        return text
    for category in categories:
        if text == f"{category}类":
            return category
    for category in ("服务", "工程", "货物"):
        if text.endswith(category) or text.endswith(f"{category}类"):
            return category
    for category in categories:
        if category in text:
            return category
    return text


def normalize_supplier_name(value: object) -> str:
    text = normalize_text(value)
    text = re.sub(r"[\s（）()【】\[\]·,，.。;；:：\-]", "", text)
    return text


def normalized_supplier_code(value: object) -> str:
    code = re.sub(r"\s", "", normalize_text(value))
    if not code or code.lower() in {"nan", "none", "null", "-", "--", "—", "–", "/", "无"}:
        return ""
    return code.upper()


def build_supplier_code_map(records: list[SmallPurchaseRecord]) -> dict[str, str]:
    """统计同名供应商唯一非空统一社会信用代码，用于回填缺失代码记录。"""

    codes_by_name: dict[str, set[str]] = {}
    for record in records:
        name = normalize_supplier_name(record.supplier_name)
        code = normalized_supplier_code(record.supplier_code)
        if name and code:
            codes_by_name.setdefault(name, set()).add(code)
    return {
        name: next(iter(codes))
        for name, codes in codes_by_name.items()
        if len(codes) == 1
    }


def supplier_key(
    record: SmallPurchaseRecord, code_map: dict[str, str] | None = None
) -> str:
    """供应商归并键：优先统一社会信用代码，其次唯一同名回填代码，最后归一后的名称。"""

    code = normalized_supplier_code(record.supplier_code)
    if code:
        return f"CODE:{code}"
    name = normalize_supplier_name(record.supplier_name)
    if name and code_map and name in code_map:
        return f"CODE:{code_map[name]}"
    return f"NAME:{name}" if name else ""


def is_test_name(name: str, patterns: list[re.Pattern]) -> bool:
    text = normalize_text(name)
    return any(pattern.search(text) for pattern in patterns)


class QualityCollector:
    """按原因聚合数据质量问题，保留少量样例及行级明细。"""

    def __init__(self, source: str) -> None:
        self.source = source
        self._items: dict[tuple[str, str], DataQualityIssue] = {}
        self._details: list[DataQualityDetail] = []

    def add(
        self,
        reason: str,
        sample: object = "",
        detail: str = "",
        count: int = 1,
        issue_type: str = "数据异常",
        *,
        row_number: int = 0,
        project_id: str = "",
        project_name: str = "",
        unit: str = "",
        status: str = "",
    ) -> None:
        key = (issue_type, reason)
        issue = self._items.get(key)
        if issue is None:
            issue = DataQualityIssue(
                source=self.source,
                reason=reason,
                detail=detail,
                issue_type=issue_type,
            )
            self._items[key] = issue
        issue.count += count

        pid = normalize_text(project_id)
        pname = normalize_text(project_name)
        if pid and pname:
            sample_text = f"{pid}|{pname}"
        elif pid or pname:
            sample_text = pid or pname
        else:
            sample_text = str(sample) if sample is not None else ""

        if sample_text and sample_text not in issue.samples and len(issue.samples) < 10:
            issue.samples.append(sample_text)

        if row_number or pid or pname or unit or status:
            self._details.append(
                DataQualityDetail(
                    source=self.source,
                    row_number=row_number,
                    project_id=pid,
                    project_name=pname,
                    unit=normalize_text(unit),
                    status=normalize_text(status),
                    issue_type=issue_type,
                    reason=reason,
                    detail=detail,
                )
            )

    def issues(self) -> list[DataQualityIssue]:
        return list(self._items.values())

    def details(self) -> list[DataQualityDetail]:
        return list(self._details)


def _record_quality_ctx(record: ProjectRecord | SmallPurchaseRecord) -> dict[str, Any]:
    return {
        "row_number": record.row_number,
        "project_id": record.project_id,
        "project_name": record.project_name,
        "unit": record.unit,
        "status": record.status,
    }


def _is_better(candidate: SmallPurchaseRecord, current: SmallPurchaseRecord) -> bool:
    candidate_time = candidate.notice_time or datetime.min
    current_time = current.notice_time or datetime.min
    if candidate_time != current_time:
        return candidate_time > current_time
    candidate_amount = candidate.deal_amount or Decimal(0)
    current_amount = current.deal_amount or Decimal(0)
    return candidate_amount > current_amount


def _dedupe_by_project(
    records: list[SmallPurchaseRecord], quality: QualityCollector
) -> list[SmallPurchaseRecord]:
    by_key: dict[str, SmallPurchaseRecord] = {}
    for record in records:
        if record.project_id:
            key = record.project_id
        else:
            date_part = record.notice_time.strftime("%Y-%m-%d") if record.notice_time else ""
            key = f"{record.unit}|{record.project_name}|{date_part}"
        current = by_key.get(key)
        if current is None:
            by_key[key] = record
            continue
        quality.add(
            "申请编号重复（已保留最新/最大成交记录）",
            record.project_id or record.project_name,
            issue_type="数据异常",
            **_record_quality_ctx(record),
        )
        if _is_better(record, current):
            by_key[key] = record
    return list(by_key.values())


def clean_small_purchase_records(
    records: list[SmallPurchaseRecord],
    config: FragmentedPurchaseConfig,
    details_out: list[DataQualityDetail] | None = None,
) -> tuple[list[SmallPurchaseRecord], list[DataQualityIssue]]:
    """过滤无效记录并去重。"""

    quality = QualityCollector("零星采购明细")
    valid: list[SmallPurchaseRecord] = []
    for record in records:
        ctx = _record_quality_ctx(record)
        if is_test_name(record.project_name, config.test_name_patterns):
            quality.add("测试/无效项目名称", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.status in config.exclude_statuses:
            quality.add(
                f"项目状态排除：{record.status}",
                record.project_name,
                issue_type="规则排除",
                **ctx,
            )
            continue
        if record.notice_time is None:
            fallback_dt = (
                getattr(record, config.date_fallback_column, None)
                if config.date_fallback
                else None
            )
            if fallback_dt is not None:
                record.notice_time = fallback_dt
                quality.add(
                    "通知书时间为空，回退结果审批时间",
                    record.project_name,
                    issue_type="数据补全",
                    **ctx,
                )
            else:
                quality.add("通知书发送时间为空", record.project_name, issue_type="数据异常", **ctx)
                continue
        if record.deal_amount is None:
            if (
                record.quote_mode in {"", "下浮点报价"}
                and record.discount_rate is not None
                and record.budget_amount is not None
                and Decimal(0) <= record.discount_rate <= Decimal(100)
            ):
                record.deal_amount = (
                    record.budget_amount
                    * (Decimal(100) - record.discount_rate)
                    / Decimal(100)
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                quality.add(
                    "下浮点报价按概算与下浮率折算成交金额",
                    record.project_name,
                    detail="按概算×(1-成交下浮率/100)折算",
                    issue_type="数据补全",
                    **ctx,
                )
            else:
                quality.add("成交金额为空", record.project_name, issue_type="数据异常", **ctx)
                continue
        if record.deal_amount < config.min_deal_amount:
            quality.add("成交金额低于最低值", record.project_name, issue_type="数据异常", **ctx)
            continue
        if record.category not in {"货物", "工程", "服务"}:
            if not record.category:
                quality.add("项目类别为空", record.project_name, issue_type="数据异常", **ctx)
            else:
                quality.add(
                    "项目类别不在统计范围",
                    f"{record.project_name}（{record.category}）",
                    detail=f"项目类别={record.category}",
                    issue_type="规则排除",
                    **ctx,
                )
            continue
        if record.budget_amount is None:
            quality.add(
                "概算金额为空",
                record.project_name,
                detail=f"成交={record.deal_amount}",
                issue_type="数据异常",
                **ctx,
            )
        if (
            (record.budget_amount is not None and record.budget_amount < Decimal("100"))
            or (record.deal_amount is not None and record.deal_amount < Decimal("100"))
            or (
                record.budget_amount is not None
                and record.budget_amount >= Decimal("1000")
                and record.deal_amount is not None
                and (record.deal_amount / record.budget_amount) < Decimal("0.05")
            )
        ):
            quality.add(
                "金额量级异常（疑似万元误填或单价填报）",
                record.project_name,
                detail=f"概算={record.budget_amount}, 成交={record.deal_amount}",
                issue_type="数据异常",
                **ctx,
            )
        valid.append(record)

    deduped = _dedupe_by_project(valid, quality)
    if details_out is not None:
        details_out.extend(quality.details())
    return deduped, quality.issues()


def _is_better_project(candidate: ProjectRecord, current: ProjectRecord) -> bool:
    if (candidate.budget_amount is not None) != (current.budget_amount is not None):
        return candidate.budget_amount is not None
    candidate_time = candidate.announcement_time or datetime.min
    current_time = current.announcement_time or datetime.min
    if candidate_time != current_time:
        return candidate_time > current_time
    candidate_amount = candidate.budget_amount or Decimal(0)
    current_amount = current.budget_amount or Decimal(0)
    return candidate_amount > current_amount


def dedupe_project_records(
    records: list[ProjectRecord], quality: QualityCollector
) -> list[ProjectRecord]:
    """对项目台账按项目编号（空编号按单位+名称+日期）去重。"""

    by_key: dict[str, ProjectRecord] = {}
    for record in records:
        if record.project_id:
            key = record.project_id
        else:
            date_part = (
                record.announcement_time.strftime("%Y-%m-%d")
                if record.announcement_time
                else ""
            )
            key = f"{record.unit}|{record.project_name}|{date_part}"
        current = by_key.get(key)
        if current is None:
            by_key[key] = record
            continue
        quality.add(
            "项目编号重复（已保留最新/最大概算记录）",
            record.project_id or record.project_name,
            issue_type="数据异常",
            **_record_quality_ctx(record),
        )
        if _is_better_project(record, current):
            by_key[key] = record
    return list(by_key.values())


def clean_project_ledger_records(
    records: list[ProjectRecord],
    config: ShouldTenderConfig,
    details_out: list[DataQualityDetail] | None = None,
) -> tuple[list[ProjectRecord], list[ProjectRecord], list[DataQualityIssue]]:
    """对项目台账按项目编号去重，并提取用于全量分母统计的有效已公告项目。"""

    quality = QualityCollector("项目台账")
    deduped = dedupe_project_records(records, quality)
    effective: list[ProjectRecord] = []
    for record in deduped:
        ctx = _record_quality_ctx(record)
        if record.status not in config.statuses:
            quality.add(
                "有效分母排除：项目状态不符合",
                record.project_name,
                detail=f"项目状态={record.status}",
                issue_type="规则排除",
                **ctx,
            )
            continue
        if record.announcement_time is None:
            quality.add(
                "有效分母排除：中标公告时间为空",
                record.project_name,
                issue_type="数据异常",
                **ctx,
            )
            continue
        if record.budget_amount is None:
            quality.add(
                "有效分母排除：概算金额为空",
                record.project_name,
                issue_type="数据异常",
                **ctx,
            )
            continue
        effective.append(record)
    if details_out is not None:
        details_out.extend(quality.details())
    return deduped, effective, quality.issues()
