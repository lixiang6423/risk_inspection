"""疑点零星采购规则：6 个月滑动窗口 + 同供应商近似名称。"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from collections.abc import Callable
from typing import Any

from ..cleaning import (
    QualityCollector,
    _record_quality_ctx,
    add_months,
    build_supplier_code_map,
    normalize_text,
    normalized_supplier_code,
    supplier_key,
    to_wan,
)
from ..config import FragmentedPurchaseConfig
from ..models import (
    DataQualityDetail,
    DataQualityIssue,
    RiskAlert,
    SmallPurchaseRecord,
)
from ..naming import NameExtractor
from ..semantic import SemanticMatcher

_APPRAISAL_SUFFIX_RE = re.compile(r"(?:成果鉴定|技术鉴定|产品鉴定)")
_QUOTED_TOPIC_RE = re.compile(r"[“\"《【][^”\"》】]{4,}[”\"》】]\s*(?:科技项目|项目)?")


def _r3_similarity_text(text: str) -> str:
    if _APPRAISAL_SUFFIX_RE.search(text):
        cleaned = _QUOTED_TOPIC_RE.sub("", text).strip(" -—·,，、;；:：")
        if cleaned:
            return cleaned
    return text


def _day_start(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


@dataclass
class _Match:
    rule: str
    group_key: str
    display_name: str
    supplier_name: str
    record: SmallPurchaseRecord
    records: list[SmallPurchaseRecord]
    window_start: datetime
    window_end: datetime
    total: Decimal
    match_method: str = "exact"
    min_similarity: float = 1.0


def _display_id(record: SmallPurchaseRecord) -> str:
    return record.project_id or f"ROW-{record.row_number}"


def _scan_group(
    records: list[SmallPurchaseRecord],
    threshold: Decimal,
    months: int,
    min_count: int = 2,
) -> tuple[list[SmallPurchaseRecord], dict[int, tuple[int, int, Decimal]]]:
    """对一组记录做 6 个月滑窗。

    返回按日期排序后的记录，以及“记录下标 -> 最佳窗口 (start, end, total)”。
    窗口为 [start, start + months)，不包含结束时刻，且至少包含 min_count 笔。
    """

    ordered = sorted(records, key=lambda item: item.notice_time)
    dates = [_day_start(item.notice_time) for item in ordered]
    prefix = [Decimal(0)]
    for item in ordered:
        prefix.append(prefix[-1] + (item.deal_amount or Decimal(0)))

    best: dict[int, tuple[int, int, Decimal]] = {}
    for index in range(len(ordered)):
        window_end = add_months(dates[index], months)
        end_index = bisect_left(dates, window_end, lo=index + 1)
        if end_index - index < min_count:
            continue
        total = prefix[end_index] - prefix[index]
        if total <= threshold:
            continue
        for record_index in range(index, end_index):
            current = best.get(record_index)
            if current is None or total > current[2]:
                best[record_index] = (index, end_index, total)
    return ordered, best


def _matches_from_group(
    records: list[SmallPurchaseRecord],
    rule: str,
    group_key: str,
    display_name: str,
    supplier_name: str,
    threshold: Decimal,
    months: int,
    match_method: str = "exact",
    min_similarity: float = 1.0,
    window_scorer: Callable[[list[SmallPurchaseRecord]], tuple[str, float]] | None = None,
) -> list[_Match]:
    ordered, best = _scan_group(records, threshold, months)
    matches: list[_Match] = []
    for record_index, (start, end, total) in best.items():
        window_records = ordered[start:end]
        if window_scorer is not None:
            win_method, win_min_sim = window_scorer(window_records)
        else:
            win_method, win_min_sim = match_method, min_similarity
        start_day = _day_start(ordered[start].notice_time)
        matches.append(
            _Match(
                rule=rule,
                group_key=group_key,
                display_name=display_name,
                supplier_name=supplier_name,
                record=ordered[record_index],
                records=window_records,
                window_start=start_day,
                window_end=add_months(start_day, months),
                total=total,
                match_method=win_method,
                min_similarity=win_min_sim,
            )
        )
    return matches


def _describe(match: _Match, matched_rules: set[str], threshold: Decimal) -> str:
    unit = match.record.unit
    name = match.display_name or match.record.extracted_name or match.record.project_name
    total_wan = to_wan(match.total)
    threshold_text = f"{to_wan(threshold):f}".rstrip("0").rstrip(".")
    start = match.window_start.strftime("%Y-%m-%d")
    end = match.window_end.strftime("%Y-%m-%d")
    count = len(match.records)
    if match.rule == "R0":
        description = (
            f"{unit}的“{name}”单笔成交金额{total_wan}万元，"
            f"超过{threshold_text}万元阈值，存在单笔超限风险。"
        )
        if matched_rules - {"R0"}:
            description += "同时命中拆单风险规则。"
        return description
    if match.rule in {"R1", "R2"}:
        description = (
            f"{unit}在{start}至{end}（不含）期间采购“{name}”共{count}笔，"
            f"成交金额合计{total_wan}万元，超过{threshold_text}万元阈值，存在拆单风险。"
        )
        if "R3" in matched_rules:
            description += "同时命中同供应商近似名称规则。"
        if "R0" in matched_rules:
            description += "同时存在单笔超限风险。"
        return description
    supplier = match.supplier_name or "未知供应商"
    description = (
        f"{unit}向供应商“{supplier}”采购名称相近的“{name}”共{count}笔，"
        f"{start}至{end}（不含）期间成交金额合计{total_wan}万元，超过{threshold_text}万元阈值，"
        "存在拆单风险。"
    )
    if "R1" in matched_rules or "R2" in matched_rules:
        description += "同时命中同单位同标的规则。"
    if "R0" in matched_rules:
        description += "同时存在单笔超限风险。"
    return description


def _group_method_and_score(records: list[SmallPurchaseRecord]) -> tuple[str, float]:
    methods = {r.match_method for r in records if r.match_method}
    scores = [r.match_score for r in records if r.match_score is not None]
    min_score = round(min(scores), 4) if scores else 1.0
    if "prototype" in methods:
        return "prototype", min_score
    if "exact" in methods:
        return "exact", min_score
    return "raw", min_score


def analyze_fragmented_purchases(
    records: list[SmallPurchaseRecord],
    config: FragmentedPurchaseConfig,
    extractor: NameExtractor,
    matcher: SemanticMatcher | None = None,
    supplier_code_map: dict[str, str] | None = None,
    details_out: list[DataQualityDetail] | None = None,
) -> tuple[list[RiskAlert], list[dict[str, Any]], list[DataQualityIssue]]:
    """计算疑点零星采购项目。

    规则：
    R0 单笔成交金额 > 阈值（单笔超限）；
    R1 同承办单位 + 货物 + 同一标的（6 个月 ≥2 笔合计 > 阈值）；
    R2 同承办单位 + 工程/服务 + 同一标的（6 个月 ≥2 笔合计 > 阈值）；
    R3 同承办单位 + 同成交供应商 + 名称相似（6 个月 ≥2 笔合计 > 阈值）。
    """

    quality = QualityCollector("疑点零星采购")
    name_sources: dict[int, str] = {}
    generic_ids: set[int] = set()

    # 第 1 层：结构去噪 + 精确同义词/关键词归一
    for record in records:
        display_id = _display_id(record)
        ctx = _record_quality_ctx(record)
        if not record.project_name:
            quality.add("项目名称为空", display_id, issue_type="数据异常", **ctx)
        if not record.unit:
            quality.add(
                "承办单位为空",
                record.project_name or display_id,
                issue_type="数据异常",
                **ctx,
            )
            record.unit = "未知单位"
        record.item_group = "货物" if record.category == "货物" else "工程/服务"

        used_item_name = False
        exact = False
        if record.category == "货物" and record.item_name:
            item_extracted = extractor.extract(record.item_name, record.category)
            item_canonical, item_exact = extractor.resolve_canonical(
                item_extracted, record.category
            )
            if item_canonical and not extractor.is_generic(item_canonical):
                record.extracted_name = item_extracted
                record.canonical_name = item_canonical
                name_sources[id(record)] = "item_name"
                exact = item_exact
                used_item_name = True

        if not used_item_name:
            record.extracted_name = extractor.extract(
                record.project_name, record.category
            )
            canonical, exact = extractor.resolve_canonical(
                record.extracted_name, record.category
            )
            record.canonical_name = canonical
            name_sources[id(record)] = "project_name"
            if not record.canonical_name or extractor.is_generic(record.canonical_name):
                quality.add(
                    "标的名称不明确，按项目名称分组",
                    record.project_name or display_id,
                    issue_type="数据异常",
                    **ctx,
                )
                fallback = normalize_text(record.project_name) or display_id
                record.extracted_name = fallback
                record.canonical_name = fallback
                generic_ids.add(id(record))
                exact = False

        record.match_method = "exact" if exact else "raw"
        record.match_score = 1.0 if exact else None

    # 第 2 层：对未精确命中词典的非泛化记录，按类别匹配标准标的向量原型库
    if matcher is not None and matcher.enabled:
        by_category: dict[str, list[SmallPurchaseRecord]] = {}
        for record in records:
            if record.match_method == "raw" and id(record) not in generic_ids:
                by_category.setdefault(record.category, []).append(record)
        for category, bucket in by_category.items():
            proto_hits = matcher.match_prototypes(
                [r.extracted_name for r in bucket if r.extracted_name],
                category,
            )
            for record in bucket:
                hit = proto_hits.get(record.extracted_name)
                if hit is not None:
                    label, score = hit
                    record.canonical_name = label
                    record.match_method = "prototype"
                    record.match_score = score

    all_matches: list[_Match] = []

    # R0：单笔成交金额超限
    for record in records:
        if record.deal_amount is not None and record.deal_amount > config.threshold:
            display_id = _display_id(record)
            all_matches.append(
                _Match(
                    rule="R0",
                    group_key=f"{record.unit}|{record.item_group}|{record.canonical_name}|R0|{display_id}",
                    display_name=record.canonical_name,
                    supplier_name=record.supplier_name,
                    record=record,
                    records=[record],
                    window_start=record.notice_time,
                    window_end=record.notice_time,
                    total=record.deal_amount,
                    match_method=record.match_method or "exact",
                    min_similarity=record.match_score if record.match_score is not None else 1.0,
                )
            )

    # 第 3 层（R1/R2）：同单位 + 同类别组 + 同一标的（≥2 笔）
    # R1（货物）默认不做组内自由向量聚类（长尾交给 R3），R2（工程/服务）对未归入标准原型的长尾做层次聚类
    exact_or_proto_groups: dict[tuple[str, str, str], list[SmallPurchaseRecord]] = {}
    tail_by_bucket: dict[tuple[str, str], list[SmallPurchaseRecord]] = {}
    for record in records:
        use_clustering = (
            matcher is not None
            and matcher.enabled
            and record.match_method == "raw"
            and id(record) not in generic_ids
            and (
                (record.item_group == "货物" and matcher.config.enable_r1_clustering)
                or (
                    record.item_group == "工程/服务"
                    and matcher.config.enable_r2_clustering
                )
            )
        )
        if use_clustering:
            tail_by_bucket.setdefault((record.unit, record.item_group), []).append(record)
        else:
            key = (record.unit, record.item_group, record.canonical_name)
            exact_or_proto_groups.setdefault(key, []).append(record)

    for (unit, item_group, name), group_records in exact_or_proto_groups.items():
        rule = "R1" if item_group == "货物" else "R2"
        group_key = f"{unit}|{item_group}|{name}"
        all_matches.extend(
            _matches_from_group(
                group_records,
                rule,
                group_key,
                name,
                "",
                config.threshold,
                config.window_months,
                window_scorer=_group_method_and_score,
            )
        )

    for (unit, item_group), tail_records in tail_by_bucket.items():
        assert matcher is not None
        rule = "R1" if item_group == "货物" else "R2"
        threshold = (
            matcher.config.prototype_threshold_goods
            if item_group == "货物"
            else matcher.config.cluster_threshold_service
        )
        texts = [r.extracted_name or r.canonical_name or r.project_name for r in tail_records]
        linkage_mode = "complete"
        clusters, min_sims, text_to_uid, raw_sim_matrix = matcher.cluster_texts_with_matrix(
            texts, threshold=threshold, linkage_method=linkage_mode
        )
        for idx_cluster, min_sim in zip(clusters, min_sims):
            cluster = [tail_records[i] for i in idx_cluster]
            representative = extractor.representative(cluster)
            distinct_names = {r.canonical_name for r in cluster}
            method = "vector_cluster" if len(distinct_names) > 1 else "raw"
            group_key = f"{unit}|{item_group}|{representative}"

            def _tail_window_scorer(
                window_records: list[SmallPurchaseRecord],
                *,
                _uid_map: dict[str, int] = text_to_uid,
                _raw_sim: Any = raw_sim_matrix,
            ) -> tuple[str, float]:
                win_names = {r.canonical_name for r in window_records}
                win_method = "vector_cluster" if len(win_names) > 1 else "raw"
                win_texts = [
                    r.extracted_name or r.canonical_name or r.project_name
                    for r in window_records
                ]
                return win_method, SemanticMatcher.min_similarity_for_subset(
                    win_texts, _uid_map, _raw_sim
                )

            all_matches.extend(
                _matches_from_group(
                    cluster,
                    rule,
                    group_key,
                    representative,
                    "",
                    config.threshold,
                    config.window_months,
                    match_method=method,
                    min_similarity=min_sim,
                    window_scorer=_tail_window_scorer,
                )
            )

    # R3：同单位 + 同成交供应商 + 名称相似簇（≥2 笔，支持同名供应商信用代码回填）
    code_map = (
        supplier_code_map
        if supplier_code_map is not None
        else build_supplier_code_map(records)
    )
    supplier_groups: dict[tuple[str, str], list[SmallPurchaseRecord]] = {}
    for record in records:
        ctx = _record_quality_ctx(record)
        key = supplier_key(record, code_map)
        if not key:
            quality.add(
                "成交供应商为空，跳过同供应商规则",
                record.project_name or _display_id(record),
                issue_type="数据异常",
                **ctx,
            )
            continue
        if not normalized_supplier_code(record.supplier_code) and key.startswith(
            "CODE:"
        ):
            quality.add(
                "同供应商缺失统一社会信用代码，已按唯一同名回填",
                record.supplier_name,
                detail=f"供应商={record.supplier_name}",
                issue_type="数据补全",
                **ctx,
            )
        supplier_groups.setdefault((record.unit, key), []).append(record)

    use_r3_semantic = (
        matcher is not None and matcher.enabled and matcher.config.enable_r3_semantic
    )
    for (unit, key), group_records in supplier_groups.items():
        clusterable = [r for r in group_records if id(r) not in generic_ids]
        if len(clusterable) < 2:
            continue
        if use_r3_semantic:
            assert matcher is not None
            texts = [
                _r3_similarity_text(
                    r.extracted_name or r.canonical_name or r.project_name
                )
                for r in clusterable
            ]
            idx_clusters, min_sims, text_to_uid, raw_sim_matrix = (
                matcher.cluster_texts_with_matrix(
                    texts,
                    threshold=matcher.config.cluster_threshold_r3,
                    linkage_method="complete",
                    boost_terms=matcher.config.r3_boost_terms,
                    boost_delta=matcher.config.r3_boost_delta,
                    boost_min_sim=matcher.config.r3_boost_min_sim,
                )
            )

            def _r3_semantic_window_scorer(
                window_records: list[SmallPurchaseRecord],
                *,
                _uid_map: dict[str, int] = text_to_uid,
                _raw_sim: Any = raw_sim_matrix,
            ) -> tuple[str, float]:
                win_texts = [
                    _r3_similarity_text(
                        r.extracted_name or r.canonical_name or r.project_name
                    )
                    for r in window_records
                ]
                return "vector_cluster", SemanticMatcher.min_similarity_for_subset(
                    win_texts, _uid_map, _raw_sim
                )

            clusters_with_scores = [
                (
                    [clusterable[i] for i in idxs],
                    min_sim,
                    "vector_cluster",
                    _r3_semantic_window_scorer,
                )
                for idxs, min_sim in zip(idx_clusters, min_sims)
            ]
        else:
            raw_clusters = extractor.cluster_records(
                clusterable, config.similarity_threshold
            )

            def _r3_bigram_window_scorer(
                window_records: list[SmallPurchaseRecord],
            ) -> tuple[str, float]:
                names = [
                    r.canonical_name or r.extracted_name or r.project_name
                    for r in window_records
                ]
                if len(set(names)) <= 1:
                    return "bigram", 1.0
                sims = [
                    extractor.similarity(names[i], names[j])
                    for i in range(len(names))
                    for j in range(i + 1, len(names))
                ]
                return "bigram", round(min(sims), 4) if sims else 1.0

            clusters_with_scores = [
                (
                    cluster,
                    1.0 if len(cluster) <= 1 else config.similarity_threshold,
                    "bigram",
                    _r3_bigram_window_scorer,
                )
                for cluster in raw_clusters
            ]

        for cluster, min_sim, r3_method, r3_scorer in clusters_with_scores:
            representative = extractor.representative(cluster)
            supplier_name = next(
                (item.supplier_name for item in cluster if item.supplier_name), ""
            )
            group_key = f"{unit}|{key}|{representative}"
            all_matches.extend(
                _matches_from_group(
                    cluster,
                    "R3",
                    group_key,
                    representative,
                    supplier_name,
                    config.threshold,
                    config.window_months,
                    match_method=r3_method,
                    min_similarity=min_sim,
                    window_scorer=r3_scorer,
                )
            )

    # 按项目合并命中规则
    by_project: dict[str, dict[str, Any]] = {}
    for match in all_matches:
        display_id = _display_id(match.record)
        key = f"FP:{display_id}"
        entry = by_project.setdefault(key, {"record": match.record, "matches": []})
        entry["matches"].append(match)

    alerts: list[RiskAlert] = []
    group_rows: dict[str, dict[str, Any]] = {}
    for alert_key, entry in by_project.items():
        record: SmallPurchaseRecord = entry["record"]
        display_id = _display_id(record)
        matches: list[_Match] = entry["matches"]
        primary = sorted(
            matches,
            key=lambda item: (-item.total, item.rule == "R0", item.window_start),
        )[0]
        matched_rules = sorted({item.rule for item in matches})

        alerts.append(
            RiskAlert(
                alert_key=alert_key,
                alert_type="疑点零星采购",
                rule_code="FRAGMENTED_PURCHASE",
                sub_rule=primary.rule,
                period_type="MONTH",
                period_key=record.notice_time.strftime("%Y-%m"),
                business_date=record.notice_time,
                unit=record.unit,
                unit_type="承办单位",
                project_id=display_id,
                project_name=record.project_name,
                category=record.category,
                supplier_name=record.supplier_name,
                supplier_code=record.supplier_code,
                budget_amount=record.budget_amount,
                deal_amount=record.deal_amount,
                risk_description=_describe(
                    primary, set(matched_rules), config.threshold
                ),
                matched_rules=",".join(matched_rules),
                group_key=primary.group_key,
                window_start=primary.window_start,
                window_end=primary.window_end,
                window_total=primary.total,
                window_project_count=len(primary.records),
                related_project_ids=[_display_id(item) for item in primary.records],
                evidence={
                    "window_rule": "[start, end)" if primary.rule != "R0" else "single_project",
                    "name_source": name_sources.get(id(record), "project_name"),
                    "extracted_name": record.extracted_name,
                    "canonical_name": record.canonical_name,
                    "match_method": record.match_method,
                    "match_score": record.match_score,
                    "matches": [
                        {
                            "rule": item.rule,
                            "group_key": item.group_key,
                            "match_method": item.match_method,
                            "min_similarity": item.min_similarity,
                            "window_start": item.window_start.isoformat(sep=" "),
                            "window_end": item.window_end.isoformat(sep=" "),
                            "window_total": str(item.total),
                            "project_ids": [_display_id(row) for row in item.records],
                        }
                        for item in matches
                    ],
                },
            )
        )

        for match in matches:
            row_key = (
                f"{match.rule}|{match.group_key}|"
                f"{match.window_start.isoformat()}|{match.window_end.isoformat()}"
            )
            row = group_rows.get(row_key)
            if row is None:
                row = {
                    "unit": record.unit,
                    "rule": match.rule,
                    "group_key": match.group_key,
                    "item_name": match.display_name,
                    "supplier_name": match.supplier_name,
                    "match_method": match.match_method,
                    "min_similarity": match.min_similarity,
                    "window_start": match.window_start,
                    "window_end": match.window_end,
                    "total": match.total,
                    "project_ids": set(),
                }
                group_rows[row_key] = row
            row["project_ids"].update(_display_id(item) for item in match.records)

    for row in group_rows.values():
        row["project_ids"] = sorted(row["project_ids"])
        row["project_count"] = len(row["project_ids"])

    if details_out is not None:
        details_out.extend(quality.details())
    return alerts, list(group_rows.values()), quality.issues()
