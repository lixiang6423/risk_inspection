from __future__ import annotations

from risk_inspection.naming import NameExtractor

from helpers import make_small


def test_extract_service_name(config) -> None:
    extractor = NameExtractor(config.naming)
    assert (
        extractor.extract("惠州惠东供电局房屋租赁零星采购项目(罗雪浓）", "服务")
        == "房屋租赁"
    )
    assert (
        extractor.extract(
            "东北区供电局承租房屋项目（东莞市常平镇环常南路卢屋村1号）", "服务"
        )
        == "承租房屋"
    )
    assert extractor.canonicalize("承租房屋", "服务") == "房屋租赁"


def test_extract_goods_name_keeps_spec(config) -> None:
    extractor = NameExtractor(config.naming)
    name = extractor.extract("2023年变电二所生产耗材（CT取油装置）", "货物")
    assert "生产耗材" in name
    assert "CT取油装置" in name


def test_service_keyword_canonicalization(config) -> None:
    extractor = NameExtractor(config.naming)
    assert (
        extractor.canonicalize(
            extractor.extract(
                "广东电网有限责任公司惠州惠阳供电局2024-2025年淡水南门大街159号B栋303号房屋租赁项目",
                "服务",
            ),
            "服务",
        )
        == "房屋租赁"
    )
    assert extractor.canonicalize("房屋租赁续租", "服务") == "房屋租赁"


def test_generic_batch_names_are_flagged(config) -> None:
    extractor = NameExtractor(config.naming)
    assert extractor.is_generic(
        extractor.extract("2025年4月第三批零星采购", "货物")
    )
    assert extractor.extract(
        "2025年变电二所零星采购(生维材料2025年第一批)", "货物"
    ) == "生维材料"
    assert (
        extractor.extract(
            "2025年变电二所零星采购(断路器机械特性在线监测装置)", "货物"
        )
        == "断路器机械特性在线监测装置"
    )


def test_similarity(config) -> None:
    extractor = NameExtractor(config.naming)
    assert extractor.similarity("办公用品A4纸", "办公用品复印纸") >= 0.6
    assert extractor.similarity("房屋租赁", "房屋装修") < 0.6


def test_cluster_records(config) -> None:
    extractor = NameExtractor(config.naming)
    records = [
        make_small(project_id="1", name="办公用品A4纸"),
        make_small(project_id="2", name="办公用品复印纸"),
        make_small(project_id="3", name="车辆租赁", category="服务"),
    ]
    for record in records:
        record.extracted_name = extractor.extract(record.project_name, record.category)
        record.canonical_name = extractor.canonicalize(
            record.extracted_name, record.category
        )
    clusters = extractor.cluster_records(records, 0.6)
    assert len(clusters) == 2
    sizes = sorted(len(cluster) for cluster in clusters)
    assert sizes == [1, 2]


def test_p1_and_p2_real_name_regressions(config) -> None:
    extractor = NameExtractor(config.naming)

    # 茂名冒号地址周转房、地址前缀周转房、无括号地址、续租统一归为“房屋租赁”
    cases = [
        ("2025年茂名供电局周转房租赁:茂南区官山四路2号大院12号902房", "服务", "房屋租赁"),
        ("茂名市官山四路2号大院9号301房周转房租赁零星采购", "服务", "房屋租赁"),
        ("【续租】河源供电局房屋租赁丽日中心城B栋606号", "服务", "房屋租赁"),
        ("阳山供电局2026年职工周转房零星采购服务项目(欧炜全)", "服务", "房屋租赁"),
        ("广东电网公司茂名供电局化州供电局长岐供电所2026年度值班用房租赁零星采购", "服务", "房屋租赁"),
        ("惠来供电局神泉供电所2027年停车场续租项目", "服务", "车位租赁"),
        ("2026年清城供电局凤城供电所车位租赁", "服务", "车位租赁"),
        ("连州供电局2026年暖心理发驿站理发零星采购服务(连州市墨丝理发店-张金群)", "服务", "暖心理发驿站理发服务"),
        ("英德局2026年员工宿舍零星采购服务", "服务", "房屋租赁"),
        ("翁源县龙仙镇建设二路283号翁江新城5栋1202房房屋租赁续租(用作周转房)", "服务", "房屋租赁"),
        ("惠阳供电局2026年-2027年淡水南门大街159号B栋303号房屋租赁合同", "服务", "房屋租赁"),
        ("龙川供电局铁场供电所石坑营业点员工宿舍租赁服务", "服务", "房屋租赁"),
        ("肇庆怀集供电局与朱达房屋租赁单一来源采购", "服务", "房屋租赁"),
        ("2025年博罗供电局房屋租赁费合同(刘进坚)", "服务", "房屋租赁"),
        ("阳山供电局青莲供电所场地租赁", "服务", "土地场地租赁"),
        ("清远供电局某变电站用地土地租赁", "服务", "土地场地租赁"),
    ]
    for raw_name, category, expected in cases:
        extracted = extractor.extract(raw_name, category)
        canonical = extractor.canonicalize(extracted, category)
        assert canonical == expected, f"{raw_name} -> {extracted} -> {canonical}"

    # “氮化镓紫外局放”与“国家能源局”不被 XX局 前缀误截
    pd_name = extractor.extract("佛山顺德供电局氮化镓紫外局放监测系统项目材料零星采购", "货物")
    assert pd_name.startswith("氮化镓紫外局放")
    nea_name = extractor.extract("国家能源局赛马争先平台中期评估审计服务采购", "服务")
    assert nea_name.startswith("国家能源局")

    # P2-0: “2024年度”不残留“度”
    annual = extractor.extract("广东电网有限责任公司2024年度社会责任报告评级服务", "服务")
    assert annual == "社会责任报告评级服务"
    assert not annual.startswith("度")

    # 货物清洗：前置“采购”与后置“物资”“单一来源”
    goods_name = extractor.extract(
        "变电管理三所采购国电南自保护装置通信插件物资零星采购(20250818)", "货物"
    )
    assert goods_name == "国电南自保护装置通信插件"
    single_src = extractor.extract("SF6密度继电器物资单一来源", "货物")
    assert single_src == "SF6密度继电器"


def test_fix02_04_07_08_naming_regressions(config) -> None:
    extractor = NameExtractor(config.naming)

    # FIX-02: 无“第”批次、月份、末尾供电局剥离及货物白名单归一
    assert extractor.extract("2025年四批五批备品备件物资采购", "货物") == "备品备件"
    assert extractor.is_generic(extractor.extract("2月份零星采购", "货物"))
    assert (
        extractor.extract("变电二所消防器材物资采购清远供电局", "货物")
        == "消防器材"
    )
    goods_cases = [
        ("南瑞继保保护装置CPU插件物资采购", "保护装置插件"),
        ("变电二所生产耗材零星采购", "生产耗材"),
        ("清远供电局消防器材购置", "消防器材"),
        ("通信日常维修包采购", "日常维修包"),
        ("变电站门禁监控设备采购", "门禁监控"),
        ("防静电劳保用品采购", "劳保用品"),
        ("办公耗材A4纸采购", "办公用品"),
        ("10kV电流互感器采购", "互感器"),
        # 科研/书名号中的门禁系统、互感器不得被白名单误吞
        ("职创项目《变电站门禁系统智能巡检》材料采购", "职创项目《变电站门禁系统智能巡检》材料"),
    ]
    for raw, expected in goods_cases:
        extracted = extractor.extract(raw, "货物")
        canonical = extractor.canonicalize(extracted, "货物")
        assert canonical == expected, f"{raw} -> {extracted} -> {canonical}"

    # FIX-04: 仓库/营业厅/值班休息室/办公场所用房/物业招租/停车场土地/媒体合作，及“供电所”不误吞“租赁...”
    rental_media_cases = [
        ("清远供电局仓库租赁服务", "房屋租赁"),
        ("梅州供电局营业厅租赁", "房屋租赁"),
        ("韶关供电局值班休息室租赁", "房屋租赁"),
        ("广州供电局物业招租服务", "房屋租赁"),
        ("某局办公场所用房服务", "房屋租赁"),
        ("某局2026年租赁某村房屋项目", "房屋租赁"),
        ("信宜供电局停车场土地租赁", "车位租赁"),
        ("广东电网有限责任公司河源东源供电局2025年度媒体合作服务项目新闻宣传服务合同", "新闻宣传服务"),
        ("河源供电局媒体合作服务", "新闻宣传服务"),
        ("东莞供电局新闻宣传服务采购", "新闻宣传服务"),
    ]
    for raw, expected in rental_media_cases:
        extracted = extractor.extract(raw, "服务")
        canonical = extractor.canonicalize(extracted, "服务")
        assert canonical == expected, f"{raw} -> {extracted} -> {canonical}"

    depot_extracted = extractor.extract(
        "2026年和平供电局租赁停车场及供电所临时堆放点项目(袁文亮)", "服务"
    )
    assert depot_extracted.startswith("租赁停车场")

    # FIX-07: 上下文感知括号/方括号提取，保留【续租】与(罗雪浓)正常剥离
    assert (
        extractor.extract("清远供电局2025年职创（便携式接地线自动收放装置）", "服务")
        == "便携式接地线自动收放装置"
    )
    assert (
        extractor.extract(
            "佛山供电局2025年职工福利费（一线员工防暑降温慰问品采购）", "服务"
        )
        == "一线员工防暑降温慰问品"
    )
    assert (
        extractor.extract(
            "【职创项目:低压线路障碍物监测装置(GDZC202307190011)】材料采购", "货物"
        )
        == "低压线路障碍物监测装置材料"
    )
    assert (
        extractor.extract(
            "韶关局职创项目【项目名称:蓄电池组熔断器监视继电器的研制】测试加工服务采购",
            "服务",
        )
        == "蓄电池组熔断器监视继电器的研制测试加工服务"
    )
    assert (
        extractor.canonicalize(
            extractor.extract(
                "2025年番禺供电局荔新大道46号和钟四村105国道边物业租赁零星项目", "服务"
            ),
            "服务",
        )
        == "房屋租赁"
    )
    assert (
        extractor.canonicalize(
            extractor.extract("【续租】河源供电局房屋租赁丽日中心城B栋606号", "服务"),
            "服务",
        )
        == "房屋租赁"
    )

    # FIX-08: 宽泛动作名词不吞并前置主体，同质限定词正常归一
    non_swallow_cases = [
        ("示波器维修服务", "示波器维修服务"),
        ("气相色谱仪维修", "气相色谱仪维修"),
        ("生产车辆保养服务", "生产车辆保养服务"),
        ("开关柜样机检测服务", "开关柜样机检测服务"),
        ("造价控制价咨询服务", "造价控制价咨询服务"),
    ]
    for raw, expected in non_swallow_cases:
        extracted = extractor.extract(raw, "服务")
        canonical, exact = extractor.resolve_canonical(extracted, "服务")
        assert not exact, f"{raw} should not swallow into {canonical}"
        assert canonical == expected

    assert extractor.canonicalize("法律咨询服务", "服务") == "法律咨询"
    assert extractor.canonicalize("造价咨询服务", "服务") == "造价咨询"
    assert extractor.canonicalize("维修服务", "服务") == "维修"


def test_challenger1_rnd_address_wrapper_brackets_and_warehouse_guard(config) -> None:
    extractor = NameExtractor(config.naming)

    # 1. 技术/研发词保护：街码、跨区等不被 _ADDRESS_MARKERS 误删
    r1 = extractor.extract(
        "韶关局职创项目【一种便捷夹持式低压街码研究】测试加工服务采购", "服务"
    )
    assert "一种便捷夹持式低压街码研究" in r1
    assert r1 != "职创项目测试加工服务"

    r2 = extractor.extract(
        "韶关局职创项目【一种便捷夹持式低压街码研究】材料采购", "货物"
    )
    assert "一种便捷夹持式低压街码研究" in r2
    assert r2 != "职创项目材料"

    r3 = extractor.extract(
        "2024年广州供电局职工技术创新项目(配用电跨区融合通信设备研究)零星采购", "服务"
    )
    assert r3 == "配用电跨区融合通信设备研究"

    # 2. “职创项目”与“职工技术创新项目”作为外层包装壳提取内层标的
    r4 = extractor.extract(
        "2025年职创项目(一种新型装置)测试加工服务(二次采购)", "服务"
    )
    assert r4 == "一种新型装置"

    # 3. 连续前置方括号循环解包
    r5 = extractor.extract(
        "【职创】【项目名称:一种新型绝缘子】测试加工服务", "服务"
    )
    assert "一种新型绝缘子" in r5
    assert "职创" not in r5

    # 4. 互感器 / 门禁监控 排除研制/研发/研究与引号/方括号科研项目
    for raw in (
        "东莞供电局2024年换流站电子互感器光纤采样综合分析仪的研制项目材料零星采购",
        '"智能互感器研制"项目材料采购',
        "韶关局职创项目【智能互感器研制】材料采购",
        "变电站门禁系统智能巡检装置研发项目材料",
    ):
        extracted = extractor.extract(raw, "货物")
        canonical, exact = extractor.resolve_canonical(extracted, "货物")
        assert not exact, f"{raw} should not collapse to {canonical}"
        assert canonical not in {"互感器", "门禁监控"}

    # 5. Reviewer minor note: “数据仓库服务”不误命中“房屋租赁”
    dw_ext = extractor.extract("数据仓库服务", "服务")
    dw_can, dw_exact = extractor.resolve_canonical(dw_ext, "服务")
    assert not dw_exact
    assert dw_can == "数据仓库服务"
    assert extractor.canonicalize("清远供电局仓库租赁服务", "服务") == "房屋租赁"
