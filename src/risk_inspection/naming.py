"""标的名称提取、归一与相似度聚类。"""

from __future__ import annotations

import re
from collections import Counter

from .cleaning import normalize_text
from .config import NamingConfig
from .models import SmallPurchaseRecord

_ADDRESS_MARKERS = re.compile(
    r"[省市区县镇乡村街]|大道|大院|小区|花园|广场|大厦|公寓|宿舍|苑|\d+[号楼室栋座层房幢]"
)
_TECH_SUBJECT_MARKERS = re.compile(
    r"(?:研究|研制|研发|装置|系统|设备|平台|工具|方法|技术|软件|模型|算法|终端|控制|检测|试验|监测|校验|分析仪|机器人|无人机|传感器|发明|街码|台区|跨区)"
)
_COMPANY_OR_UNIT_MARKERS = (
    "有限公司",
    "股份公司",
    "有限责任公司",
    "研究院",
    "供电局",
    "供电所",
)
_PURE_DATE = re.compile(r"^(?:20\d{2}年?)?(?:\d{1,2}月)?(?:\d{1,2}日)?$")
_PURE_NUMBER = re.compile(r"^\d{4,}$")
_GOODS_TRAILING_NOISE = ("单一来源", "物资")
_GOODS_RND_EXCLUSIONS = ("职创", "研制", "研发", "研究", "《", "“", '"', "【")
_GENERIC_NAMES = {
    "零星",
    "零星采购",
    "采购",
    "项目",
    "服务",
    "工程",
    "货物",
    "物资",
    "材料",
    "设备",
    "月",
    "二次",
    "三次",
    "重新采购",
}
_GENERIC_WRAPPERS = _GENERIC_NAMES | {
    "职创",
    "职创项目",
    "职工技术创新",
    "职工技术创新项目",
    "职工福利费",
}
_NOISE_TAG_RE = re.compile(
    r"^(?:续租|非续租|新租|单一来源|含税|不含税|二次采购|三次采购|重新采购|紧急|补充|零星采购|零星|第?[一二三四五六七八九十百\d]+批)$"
)
_LEADING_BRACKET_RE = re.compile(r"^(?:\[([^\]]*)\]|【([^】]*)】)\s*(.*)$")
_CODE_IN_BRACKET_RE = re.compile(
    r"[（(](?:GDZC|030\d{3})[A-Za-z0-9]+[）)]", re.IGNORECASE
)
_GOODS_TRAILING_BUREAU_RE = re.compile(
    r"(?:[（(][^（）()]*局[）)]|[\u4e00-\u9fa5]{2,6}供电(?:分?局|所))$"
)
_NON_SWALLOW_BARE_NOUNS = {
    "维修",
    "维护",
    "保养",
    "检测",
    "咨询",
    "培训",
    "印刷",
    "评估",
    "设计",
    "审计",
}


def _normalize_for_match(text: str) -> str:
    text = normalize_text(text)
    text = re.sub(r"[\s（）()【】\[\]·,，.。;；:：、\-—_/\\|]", "", text)
    return text


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _looks_like_location_or_date(text: str) -> bool:
    stripped = normalize_text(text)
    if not stripped:
        return True
    if _PURE_NUMBER.fullmatch(stripped):
        return True
    if _PURE_DATE.fullmatch(stripped) and any(char.isdigit() for char in stripped):
        return True
    if (
        _TECH_SUBJECT_MARKERS.search(stripped)
        or stripped.startswith(("一种", "一款", "基于"))
    ) and not any(marker in stripped for marker in _COMPANY_OR_UNIT_MARKERS):
        return False
    if _ADDRESS_MARKERS.search(stripped):
        return True
    return False


class NameExtractor:
    """从项目名称中提取标的名称，并做同义词归一和相似度判断。"""

    def __init__(self, config: NamingConfig) -> None:
        self.config = config
        self.prefix_patterns = [re.compile(pattern) for pattern in config.boilerplate_prefixes]
        self.suffixes = sorted(config.boilerplate_suffixes, key=len, reverse=True)
        self.keywords = {
            category: sorted(words, key=len, reverse=True)
            for category, words in config.keywords.items()
        }
        self._synonym_items = sorted(
            config.synonyms.items(), key=lambda item: len(item[0]), reverse=True
        )
        self._all_keywords = sorted(
            {word for words in config.keywords.values() for word in words},
            key=len,
            reverse=True,
        )

    def extract(self, project_name: str, category: str) -> str:
        """清洗项目名称，得到标的名称候选。"""

        original = normalize_text(project_name)
        if not original:
            return ""
        text = self._unwrap_leading_brackets(original, category)
        text = self._strip_prefixes(text)

        outer_only = self._clean_without_parens(text, category)
        _, outer_exact = self.resolve_canonical(outer_only, category)
        outer_base = re.sub(
            r"(?:测试加工服务|加工测试服务|测试服务|加工服务|测试加工|加工测试|材料)$",
            "",
            outer_only,
        ).strip()
        outer_is_wrapper = (
            not outer_only
            or outer_only in _GENERIC_WRAPPERS
            or outer_base in _GENERIC_WRAPPERS
            or self.is_generic(outer_only)
        )
        outer_degenerate = outer_is_wrapper or (
            len(outer_only) <= 4 and not outer_exact
        )

        text = self._remove_parentheses(
            text,
            category,
            outer_is_wrapper=outer_is_wrapper,
            outer_degenerate=outer_degenerate,
        )
        text = self._strip_prefixes(text)
        if category in {"工程", "服务"}:
            text = self._strip_colon_address(text)
        text = self._strip_suffixes(text)
        text = self._remove_noise(text)
        if category == "货物":
            text = _GOODS_TRAILING_BUREAU_RE.sub("", text).strip()
            text = self._clean_goods_phrase(text)
        text = text.strip(" -—·,，、;；:：")
        return text or original

    def resolve_canonical(self, name: str, category: str) -> tuple[str, bool]:
        """同义词/关键词精确归一，返回 (归一名称, 是否精确命中词典/关键词)。"""

        text = _normalize_for_match(name)
        if not text:
            return "", False
        if text in self.config.synonyms:
            return self.config.synonyms[text], True
        for key, value in self._synonym_items:
            if value in _NON_SWALLOW_BARE_NOUNS:
                continue
            if value == "房屋租赁" and "数据仓库" in text:
                continue
            normalized_key = _normalize_for_match(key)
            if normalized_key in text and len(text) - len(normalized_key) <= 4:
                return value, True
        if category == "货物":
            has_rnd_marker = any(
                marker in name or marker in text for marker in _GOODS_RND_EXCLUSIONS
            )
            if "保护装置" in text and "插件" in text:
                return "保护装置插件", True
            if "生产耗材" in text or "生维材料" in text:
                return "生产耗材", True
            if "消防器材" in text:
                return "消防器材", True
            if "日常维修包" in text:
                return "日常维修包", True
            if ("门禁监控" in text or "门禁系统" in text) and not has_rnd_marker:
                return "门禁监控", True
            if "劳保用品" in text:
                return "劳保用品", True
            if "办公用品" in text or "办公耗材" in text:
                return "办公用品", True
            if "互感器" in text and not has_rnd_marker:
                return "互感器", True
        if category in {"工程", "服务"}:
            if re.search(r"租赁.{0,8}房屋", text) or re.search(
                r"(?:\d+[号房]?|房)房屋$", text
            ):
                return "房屋租赁", True
            if (
                "仓库" in text
                and "数据仓库" not in text
                and ("租赁" in text or "服务" in text)
            ):
                return "房屋租赁", True
            for keyword in self.keywords.get(category, []):
                normalized_keyword = _normalize_for_match(keyword)
                if not normalized_keyword:
                    continue
                canonical = self.config.synonyms.get(keyword, keyword)
                if canonical == "房屋租赁" and "数据仓库" in text:
                    continue
                # 服务/工程名称通常以标的结尾（前面是地址、单位等噪声），
                # 或标的开头后只跟“服务/工程/合同/续租/新租”或地址房号后缀。
                for tail_suffix in ("", "服务", "工程", "合同", "费合同", "续租", "新租", "零星"):
                    if text.endswith(normalized_keyword + tail_suffix):
                        return canonical, True
                if text.startswith(normalized_keyword):
                    tail = text[len(normalized_keyword) :]
                    if len(tail) <= 2:
                        return canonical, True
                    stripped_tail = re.sub(r"^(?:续租|新租|合同|项目|服务)", "", tail)
                    if _looks_like_location_or_date(stripped_tail):
                        return canonical, True
        return text, False

    def canonicalize(self, name: str, category: str) -> str:
        """同义词归一并得到分组键。"""

        canonical, _ = self.resolve_canonical(name, category)
        return canonical

    def is_generic(self, name: str) -> bool:
        """判断名称是否过于泛化，不能作为分组键。"""

        text = _normalize_for_match(name)
        if not text or len(text) < 2:
            return True
        if text in _GENERIC_NAMES:
            return True
        if re.fullmatch(r"\d{1,2}月份?", text):
            return True
        return False

    def similarity(self, left: str, right: str) -> float:
        """名称相似度：完全一致/包含/共享关键词优先，否则用字符 bigram Jaccard。"""

        a = _normalize_for_match(left)
        b = _normalize_for_match(right)
        if not a or not b:
            return 0.0
        if a == b:
            return 1.0
        if min(len(a), len(b)) >= 2 and (a in b or b in a):
            return 0.9
        for keyword in self._all_keywords:
            normalized_keyword = _normalize_for_match(keyword)
            if len(normalized_keyword) >= 3 and normalized_keyword in a and normalized_keyword in b:
                return 0.75
        bigrams_a = _bigrams(a)
        bigrams_b = _bigrams(b)
        if not bigrams_a or not bigrams_b:
            return 0.0
        return len(bigrams_a & bigrams_b) / len(bigrams_a | bigrams_b)

    def cluster_records(
        self, records: list[SmallPurchaseRecord], threshold: float
    ) -> list[list[SmallPurchaseRecord]]:
        """在同一单位+供应商内，按名称相似度做并查集聚类。"""

        if not records:
            return []
        parent = list(range(len(records)))

        def find(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        def union(left: int, right: int) -> None:
            root_left, root_right = find(left), find(right)
            if root_left != root_right:
                parent[root_right] = root_left

        for i in range(len(records)):
            for j in range(i + 1, len(records)):
                left_name = records[i].canonical_name or records[i].extracted_name
                right_name = records[j].canonical_name or records[j].extracted_name
                if self.similarity(left_name, right_name) >= threshold:
                    union(i, j)

        clusters: dict[int, list[SmallPurchaseRecord]] = {}
        for index, record in enumerate(records):
            clusters.setdefault(find(index), []).append(record)
        return list(clusters.values())

    @staticmethod
    def representative(records: list[SmallPurchaseRecord]) -> str:
        names = [record.canonical_name or record.extracted_name for record in records]
        counts = Counter(name for name in names if name)
        if not counts:
            return ""
        return sorted(counts.items(), key=lambda item: (-item[1], -len(item[0])))[0][0]

    def _strip_prefixes(self, text: str) -> str:
        changed = True
        while changed and text:
            changed = False
            for pattern in self.prefix_patterns:
                replaced = pattern.sub("", text, count=1).strip()
                if replaced and replaced != text:
                    text = replaced
                    changed = True
        return text

    def _strip_suffixes(self, text: str) -> str:
        changed = True
        while changed and text:
            changed = False
            for suffix in self.suffixes:
                if text.endswith(suffix) and len(text) > len(suffix):
                    text = text[: -len(suffix)].strip()
                    changed = True
        return text

    def _clean_without_parens(self, text: str, category: str) -> str:
        cleaned = re.sub(r"[（(][^（）()]*[）)]", "", text)
        if category in {"工程", "服务"}:
            cleaned = self._strip_colon_address(cleaned)
        cleaned = self._strip_suffixes(cleaned)
        cleaned = self._remove_noise(cleaned)
        if category == "货物":
            cleaned = _GOODS_TRAILING_BUREAU_RE.sub("", cleaned).strip()
            cleaned = self._clean_goods_phrase(cleaned)
        return cleaned.strip(" -—·,，、;；:：")

    def _unwrap_leading_brackets(self, text: str, category: str) -> str:
        def replace_bracket(match: re.Match[str]) -> str:
            tag = (match.group(1) or match.group(2) or "").strip()
            if (
                not tag
                or _NOISE_TAG_RE.fullmatch(tag)
                or _looks_like_location_or_date(tag)
            ):
                return ""
            subject = re.sub(
                r"^(?:项目名称|职创项目|职工技术创新项目)[:：]?\s*", "", tag
            ).strip()
            subject = _CODE_IN_BRACKET_RE.sub("", subject).strip()
            return subject

        leading_subjects: list[str] = []
        current = text
        while current:
            match = _LEADING_BRACKET_RE.match(current)
            if not match:
                break
            tag = (match.group(1) or match.group(2) or "").strip()
            rest = (match.group(3) or "").strip()
            if (
                not tag
                or _NOISE_TAG_RE.fullmatch(tag)
                or _looks_like_location_or_date(tag)
            ):
                current = rest
                continue
            subject = re.sub(
                r"^(?:项目名称|职创项目|职工技术创新项目)[:：]?\s*", "", tag
            ).strip()
            subject = _CODE_IN_BRACKET_RE.sub("", subject).strip()
            if subject and subject not in _GENERIC_WRAPPERS:
                leading_subjects.append(subject)
            current = rest

        if leading_subjects:
            subject = " ".join(leading_subjects)
            rest_clean = (
                self._clean_without_parens(self._strip_prefixes(current), category)
                if current
                else ""
            )
            if (
                not rest_clean
                or rest_clean in _GENERIC_WRAPPERS
                or self.is_generic(rest_clean)
                or len(rest_clean) <= 2
                or rest_clean in {"测试加工服务", "加工测试", "测试服务", "加工测试服务", "测试加工"}
            ):
                if rest_clean and not subject.endswith(rest_clean):
                    return f"{subject}{rest_clean}"
                return subject or current
            current = f"{subject} {current}".strip()

        # 处理句中【...】/[...]（如“韶关局职创项目【项目名称:...】材料采购”）
        if "[" in current or "【" in current:
            had_substantive = False

            def replace_inline(m: re.Match[str]) -> str:
                nonlocal had_substantive
                res = replace_bracket(m)
                if res:
                    had_substantive = True
                return res

            updated = re.sub(
                r"(?:\[([^\]]*)\]|【([^】]*)】)", replace_inline, current
            ).strip()
            if had_substantive:
                updated = self._strip_prefixes(updated)
                updated = re.sub(
                    r"^[\u4e00-\u9fa5]{0,8}?(?:职工技术创新项目|职创项目|职工技术创新|职创)\s*",
                    "",
                    updated,
                ).strip()
            return updated
        return current

    def _remove_parentheses(
        self,
        text: str,
        category: str,
        *,
        outer_is_wrapper: bool = False,
        outer_degenerate: bool = False,
    ) -> str:
        if outer_degenerate:
            inner_subjects: list[str] = []
            for match in re.finditer(r"[（(]([^（）()]*)[）)]", text):
                content = match.group(1).strip()
                if (
                    content
                    and not _looks_like_location_or_date(content)
                    and not _NOISE_TAG_RE.fullmatch(content)
                    and len(_normalize_for_match(content)) >= 4
                ):
                    inner_subjects.append(content)
            if outer_is_wrapper and inner_subjects:
                return " ".join(inner_subjects)

        def replace(match: re.Match[str]) -> str:
            content = match.group(1).strip()
            if not content:
                return ""
            if _NOISE_TAG_RE.fullmatch(content) or _looks_like_location_or_date(content):
                return ""
            if outer_degenerate and len(_normalize_for_match(content)) >= 4:
                return content
            if category in {"工程", "服务"}:
                return ""
            return content

        return re.sub(r"[（(]([^（）()]*)[）)]", replace, text)

    @staticmethod
    def _strip_colon_address(text: str) -> str:
        for sep in (":", "："):
            if sep in text:
                left, right = text.split(sep, 1)
                if left.strip() and _looks_like_location_or_date(right):
                    return left.strip()
        return text

    @staticmethod
    def _clean_goods_phrase(text: str) -> str:
        stripped = re.sub(r"^采购(?=[^项])", "", text).strip()
        if len(stripped) >= 2 and stripped not in _GENERIC_NAMES:
            text = stripped
        for suffix in _GOODS_TRAILING_NOISE:
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                candidate = text[: -len(suffix)].strip()
                if candidate not in _GENERIC_NAMES:
                    text = candidate
        return text

    @staticmethod
    def _remove_noise(text: str) -> str:
        text = re.sub(r"20\d{6}", "", text)
        text = re.sub(r"20\d{2}\s*年?度?(?:\d{1,2}月份?)?", "", text)
        text = re.sub(r"第?[一二三四五六七八九十百\d]+批", "", text)
        text = re.sub(r"[（(][^（）()]*[）)]", "", text)
        text = re.sub(r"\[[^\]]*\]|【[^】]*】", "", text)
        without_mid = re.sub(r"零星采购", "", text)
        if without_mid.strip():
            text = without_mid
        text = re.sub(r"\s+", "", text)
        return text
