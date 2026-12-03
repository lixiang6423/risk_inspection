from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from risk_inspection.naming import NameExtractor
from risk_inspection.rules.fragmented_purchase import analyze_fragmented_purchases
from risk_inspection.semantic import (
    OpenAIEmbeddingProvider,
    SemanticMatcher,
    SqliteVectorCache,
)

from helpers import make_small


class _FakeHttpResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


class _FakeHttpClient:
    def __init__(self) -> None:
        self.calls = 0

    def post(self, url: str, json: dict, headers: dict) -> _FakeHttpResponse:
        self.calls += 1
        items = []
        for idx, text in enumerate(json["input"]):
            vec = [1.0, 0.0, 0.0] if "租" in text or "房" in text else [0.0, 1.0, 0.0]
            items.append({"index": idx, "embedding": vec})
        return _FakeHttpResponse({"data": items})


def test_tfidf_prototype_and_clustering(config) -> None:
    sem_cfg = replace(
        config.semantic,
        provider="tfidf",
        prototype_threshold_service=0.25,
        cluster_threshold_r3=0.30,
    )
    matcher = SemanticMatcher(sem_cfg)
    hits = matcher.match_prototypes(["办公场所租住合同", "门卫安保值守"], "服务")
    assert hits["门卫安保值守"][0] == "保安"

    clusters, min_sims = matcher.cluster_texts(
        ["10kV保护装置液晶插件", "10kV保护装置通信插件", "办公桌椅采购"],
        threshold=0.35,
    )
    sizes = sorted(len(c) for c in clusters)
    assert sizes == [1, 2]
    assert all(0.0 <= s <= 1.0 for s in min_sims)


def test_openai_provider_uses_sqlite_cache(tmp_path: Path) -> None:
    cache_path = tmp_path / "vec_cache.db"
    client = _FakeHttpClient()
    provider = OpenAIEmbeddingProvider(
        api_base="http://localhost:8000/v1",
        model="bge-m3",
        api_key_env="",
        cache_path=cache_path,
        http_client=client,
    )
    vecs1 = provider.embed(["房屋租赁", "食堂供餐"])
    assert vecs1.shape == (2, 3)
    assert client.calls == 1

    # 第二次全部命中 SQLite 缓存，不再发 HTTP 请求
    vecs2 = provider.embed(["房屋租赁", "食堂供餐"])
    assert vecs2.shape == (2, 3)
    assert client.calls == 1

    cache = SqliteVectorCache(cache_path)
    got = cache.get_many("openai:http://localhost:8000/v1:bge-m3", ["房屋租赁"])
    assert "房屋租赁" in got

    # 不同 api_base 的同名模型缓存彼此隔离（FIX-12c）
    client2 = _FakeHttpClient()
    provider2 = OpenAIEmbeddingProvider(
        api_base="http://other-host:9000/v1",
        model="bge-m3",
        api_key_env="",
        cache_path=cache_path,
        http_client=client2,
    )
    provider2.embed(["房屋租赁"])
    assert client2.calls == 1


def test_local_onnx_bge_small_zh_prototype_and_goods_guard(
    config, tmp_path: Path
) -> None:
    sem_cfg = replace(
        config.semantic,
        provider="local_onnx",
        cache_path=str(tmp_path / "onnx_cache.db"),
    )
    matcher = SemanticMatcher(sem_cfg)
    extractor = NameExtractor(config.naming)

    # 1. 服务类：词典未写但语义指向标准原型
    r1 = make_small(
        project_id="S1",
        name="食堂工作餐配餐服务",
        category="服务",
        notice=datetime(2026, 1, 10),
        deal="30000",
        supplier="餐饮甲",
        code="C1",
    )
    r2 = make_small(
        project_id="S2",
        name="职工餐厅供餐及食材配送",
        category="服务",
        notice=datetime(2026, 2, 10),
        deal="30000",
        supplier="餐饮乙",
        code="C2",
    )
    # 2. 货物类：不同科研/职创材料即使开启 R1 聚类（0.84 高阈值）也不得误聚到一起
    g1 = make_small(
        project_id="G1",
        name="“无人机可挂载的模块化便携式验电设备”项目材料费零星采购",
        category="货物",
        notice=datetime(2026, 1, 15),
        deal="30000",
        supplier="科技甲",
        code="G-C1",
    )
    g2 = make_small(
        project_id="G2",
        name="“一种基于人工智能的输电线路激光驱鸟装置”项目各模块元件材料零星采购",
        category="货物",
        notice=datetime(2026, 2, 15),
        deal="30000",
        supplier="科技乙",
        code="G-C2",
    )

    alerts, groups, _ = analyze_fragmented_purchases(
        [r1, r2, g1, g2], config.fragmented, extractor, matcher=matcher
    )
    alert_ids = {a.project_id for a in alerts}
    assert alert_ids == {"S1", "S2"}
    assert all(a.evidence["canonical_name"] == "食堂" for a in alerts)
    assert all(a.evidence["match_method"] == "prototype" for a in alerts)
    assert all(Decimal("0.8") <= Decimal(str(a.evidence["match_score"])) <= Decimal("1.0") for a in alerts)
    assert groups[0]["match_method"] == "prototype"

    # 3. 验证本地缓存已落盘
    cache = SqliteVectorCache(tmp_path / "onnx_cache.db")
    assert len(cache.get_many(sem_cfg.model, [r1.extracted_name])) == 1


def test_r3_shared_term_boost_recalls_protection_plugins_and_consumables(
    config, tmp_path: Path
) -> None:
    sem_cfg = replace(
        config.semantic,
        provider="local_onnx",
        cache_path=str(tmp_path / "onnx_r3_cache.db"),
    )
    matcher = SemanticMatcher(sem_cfg)
    extractor = NameExtractor(config.naming)

    records = [
        make_small(
            project_id="P1",
            unit="广州供电局",
            name="变电管理三所采购南瑞继保保护装置CPU插件物资零星采购(20250701)",
            category="货物",
            notice=datetime(2025, 7, 3),
            deal="20000",
            supplier="供应商X",
            code="CX",
        ),
        make_small(
            project_id="P2",
            unit="广州供电局",
            name="变电管理三所采购10kV保护装置电源保护插件物资零星采购(20250418)",
            category="货物",
            notice=datetime(2025, 5, 12),
            deal="20000",
            supplier="供应商X",
            code="CX",
        ),
        make_small(
            project_id="P3",
            unit="广州供电局",
            name="变电管理三所采购10kV保护装置液晶插件物资零星采购(20240415)",
            category="货物",
            notice=datetime(2025, 4, 24),
            deal="20000",
            supplier="供应商X",
            code="CX",
        ),
        # 不同单位+不同供应商的“监测装置”不触发 R3 定向加权
        make_small(
            project_id="M1",
            unit="韶关供电局",
            name="韶关局职创项目研制一种低压台变泄露电流监测装置加工测试",
            category="货物",
            notice=datetime(2025, 1, 10),
            deal="30000",
            supplier="供应商Y",
            code="CY",
        ),
        make_small(
            project_id="M2",
            unit="清远供电局",
            name="一种配电台架可视化及智能测温监测装置推广",
            category="货物",
            notice=datetime(2025, 2, 10),
            deal="30000",
            supplier="供应商Z",
            code="CZ",
        ),
        # 同单位+同供应商但低相似度（<0.60）不触发 R3
        make_small(
            project_id="L1",
            unit="梅州供电局",
            name="职工食堂大米食用油物资购置",
            category="货物",
            notice=datetime(2025, 1, 10),
            deal="30000",
            supplier="供应商L",
            code="CL",
        ),
        make_small(
            project_id="L2",
            unit="梅州供电局",
            name="变电站高压绝缘靴试验仪器购置",
            category="货物",
            notice=datetime(2025, 2, 10),
            deal="30000",
            supplier="供应商L",
            code="CL",
        ),
    ]

    alerts, _, _ = analyze_fragmented_purchases(
        records, config.fragmented, extractor, matcher=matcher
    )
    alert_ids = {a.project_id for a in alerts}
    assert {"P1", "P2", "P3"} <= alert_ids
    assert {"M1", "M2", "L1", "L2"}.isdisjoint(alert_ids)


def test_r3_carrier_mismatch_guard_and_appraisal_complete_linkage(
    config, tmp_path: Path
) -> None:
    sem_cfg = replace(
        config.semantic,
        provider="local_onnx",
        cache_path=str(tmp_path / "onnx_guard_cache.db"),
    )
    matcher = SemanticMatcher(sem_cfg)
    extractor = NameExtractor(config.naming)

    records = [
        # 运营商互斥隔离：中国电信 vs 中国移动 不合并，移动摄像头不受“移动”误伤
        make_small(
            project_id="TEL1",
            unit="A供电局",
            name="5G电力交易电信专网卡定位服务",
            category="服务",
            notice=datetime(2025, 3, 1),
            deal="30000",
            supplier="某代理商",
            code="C_TEL",
        ),
        make_small(
            project_id="MOB1",
            unit="A供电局",
            name="5G电力交易移动专网卡定位服务",
            category="服务",
            notice=datetime(2025, 3, 15),
            deal="30000",
            supplier="某代理商",
            code="C_TEL",
        ),
        # 科技成果鉴定：长引号课题剥离 + boost + complete 聚类召回 R3
        make_small(
            project_id="APP1",
            unit="佛山供电局",
            name="2025年《新型智能配网防雷系统关键技术研究》科技成果鉴定服务",
            category="服务",
            notice=datetime(2025, 4, 1),
            deal="30000",
            supplier="广东省机械行业协会",
            code="C_APP",
        ),
        make_small(
            project_id="APP2",
            unit="佛山供电局",
            name="2025年《变电站无人机自主巡检路径优化研究》科技项目技术鉴定服务",
            category="服务",
            notice=datetime(2025, 5, 1),
            deal="30000",
            supplier="广东省机械行业协会",
            code="C_APP",
        ),
        # 互不相关的职创项目（complete 聚类确保不会链式合并）
        make_small(
            project_id="ZC1",
            unit="中山供电局",
            name="职创项目（便携式接地线自动收放装置）",
            category="货物",
            notice=datetime(2025, 4, 1),
            deal="30000",
            supplier="供应商W",
            code="CW",
        ),
        make_small(
            project_id="ZC2",
            unit="中山供电局",
            name="职创项目（变电站防凝露除湿智能控制箱）",
            category="货物",
            notice=datetime(2025, 5, 1),
            deal="30000",
            supplier="供应商W",
            code="CW",
        ),
    ]

    alerts, _, _ = analyze_fragmented_purchases(
        records, config.fragmented, extractor, matcher=matcher
    )
    alert_ids = {a.project_id for a in alerts}
    assert {"APP1", "APP2"} <= alert_ids
    assert {"TEL1", "MOB1", "ZC1", "ZC2"}.isdisjoint(alert_ids)

    # 验证“移动摄像头”未被运营商实体隔离误标记为移动运营商
    clusters, _ = matcher.cluster_texts(
        ["移动摄像头设备采购", "高清移动摄像头购置"],
        threshold=0.60,
        linkage_method="complete",
    )
    assert len(clusters) == 1


def test_cluster_texts_min_similarity_uses_unboosted_raw_cosine_and_extended_carriers(
    config,
) -> None:
    import numpy as np

    class _FixedVecProvider:
        def embed(self, texts: list[str]) -> np.ndarray:
            # cos(v0, v1) == 0.65，即使加 boost_delta=0.08，返回的 min_similarity 仍必须为 0.65
            vecs = {
                "保护装置CPU插件": [1.0, 0.0],
                "保护装置液晶插件": [0.65, float(np.sqrt(1.0 - 0.65**2))],
                "移动通信专线服务": [1.0, 0.0],
                "电信宽带专线服务": [0.99, float(np.sqrt(1.0 - 0.99**2))],
                "联通专线接入服务": [0.98, float(np.sqrt(1.0 - 0.98**2))],
                "移动无线专网服务": [0.97, float(np.sqrt(1.0 - 0.97**2))],
            }
            return np.asarray([vecs[t] for t in texts], dtype=np.float32)

    sem_cfg = replace(config.semantic, provider="tfidf")
    matcher = SemanticMatcher(sem_cfg, provider=_FixedVecProvider())

    clusters, min_sims = matcher.cluster_texts(
        ["保护装置CPU插件", "保护装置液晶插件"],
        threshold=0.60,
        linkage_method="complete",
        boost_terms=["保护装置"],
        boost_delta=0.08,
        boost_min_sim=0.60,
    )
    assert clusters == [[0, 1]]
    assert min_sims == [0.65]

    carrier_clusters, _ = matcher.cluster_texts(
        [
            "移动通信专线服务",
            "电信宽带专线服务",
            "联通专线接入服务",
            "移动无线专网服务",
        ],
        threshold=0.60,
        linkage_method="complete",
    )
    assert sorted(carrier_clusters) == [[0, 3], [1], [2]]
