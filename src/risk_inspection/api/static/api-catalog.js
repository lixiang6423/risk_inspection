/* 全部 19 个 /api/v1 端点目录定义与多语言代码生成器 */
"use strict";

(function () {
  const SAMPLE_JSON_BODY = {
    project_ledger: [
      {
        unit: "广州供电局",
        project_name: "2026年办公家具采购",
        project_id: "J-PRJ001",
        category: "货物",
        status: "中标公告",
        procurement_method: "公开谈判",
        budget_amount: 2500000,
        announcement_time: "2026-03-01",
      },
    ],
    small_purchase: [
      {
        unit: "深圳供电局",
        project_name: "办公用品采购",
        project_id: "J-LX001",
        category: "货物",
        budget_amount: 30000,
        supplier_name: "供应商甲",
        supplier_code: "S-001",
        deal_amount: 28000,
        notice_time: "2026-03-05",
        status: "采购完成",
      },
      {
        unit: "深圳供电局",
        project_name: "办公用品采购",
        project_id: "J-LX002",
        category: "货物",
        budget_amount: 30000,
        supplier_name: "供应商甲",
        supplier_code: "S-001",
        deal_amount: 27000,
        notice_time: "2026-04-10",
        status: "采购完成",
      },
    ],
    async_mode: false,
    keep_in_memory: true,
    use_semantic: false,
    sections: "all",
  };

  const ENDPOINTS = [
    /* -------- 1. 任务触发 -------- */
    {
      id: "create_excel_task",
      group: "任务触发",
      method: "POST",
      path: "/api/v1/tasks",
      title: "上传 Excel 触发分析",
      summary: "multipart/form-data 上传两份台账 .xlsx 触发分析；async_mode=true 返回 202，false 返回 200",
      mode: "multipart",
      fileFields: [
        { name: "project_ledger", label: "项目台账 (.xlsx)" },
        { name: "small_purchase", label: "零星采购 (.xlsx)" },
      ],
      formFields: [
        { name: "async_mode", label: "async_mode", options: ["true", "false"], default: "true" },
        { name: "reuse_existing", label: "reuse_existing", options: ["false", "true"], default: "false" },
        { name: "keep_in_memory", label: "keep_in_memory", options: ["false", "true"], default: "false" },
        { name: "use_semantic", label: "use_semantic", options: ["", "true", "false"], default: "" },
        { name: "period", label: "period", placeholder: "YYYY 或 YYYY-MM" },
        { name: "unit", label: "unit", placeholder: "如：湛江供电局" },
        { name: "sections", label: "sections", placeholder: "summary,alerts 或 all" },
        { name: "callback_url", label: "callback_url", placeholder: "http://..." },
        { name: "callback_include_result", label: "callback_include_result", options: ["false", "true"], default: "false" },
        { name: "config_override", label: "config_override (JSON 串)", placeholder: '{"fragmented_purchase":{"threshold":60000}}' },
      ],
    },
    {
      id: "create_json_task",
      group: "任务触发",
      method: "POST",
      path: "/api/v1/tasks/json",
      title: "推送 JSON 台账数组",
      summary: "直接推送结构化 JSON 台账数组触发规则分析（已预置可直接执行的示例）",
      mode: "json",
      sampleBody: SAMPLE_JSON_BODY,
    },

    /* -------- 2. 进度与任务 -------- */
    {
      id: "list_tasks",
      group: "进度与任务",
      method: "GET",
      path: "/api/v1/tasks",
      title: "列出内存任务列表",
      summary: "分页查看当前服务端内存中保留的任务进度摘要",
      mode: "json",
      queryParams: [
        { name: "status", label: "status", options: ["", "QUEUED", "RUNNING", "SUCCESS", "FAILED"] },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "get_task_progress",
      group: "进度与任务",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/progress",
      title: "轮询单任务进度",
      summary: "返回阶段、百分比 (0~100)、metrics 与 stage_history，支持 task_id=latest",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest", placeholder: "task_id 或 latest" }],
    },
    {
      id: "stream_task_events",
      group: "进度与任务",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/events",
      title: "SSE 实时进度流",
      summary: "建立 EventSource 监听 progress / done 实时事件流，终态自动结束",
      mode: "sse",
      pathParams: [{ name: "task_id", default: "latest", placeholder: "task_id 或 latest" }],
    },
    {
      id: "delete_task",
      group: "进度与任务",
      method: "DELETE",
      path: "/api/v1/tasks/{task_id}",
      title: "释放任务内存结果",
      summary: "释放任务在服务端缓存的结果（不删除已上传的 Excel 槽位文件）",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest", placeholder: "task_id 或 latest" }],
    },

    /* -------- 3. 结果与导出 -------- */
    {
      id: "get_task_result",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/result",
      title: "拉取主分析结果",
      summary: "一次性拉取结果（支持 sections 裁剪与 period/unit 联动过滤）",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "sections", label: "sections", default: "summary", placeholder: "summary,indicators,alerts 或 all" },
        { name: "period", label: "period", placeholder: "YYYY 或 YYYY-MM" },
        { name: "unit", label: "unit", placeholder: "筛选单位" },
      ],
    },
    {
      id: "get_task_indicators",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/indicators",
      title: "分页拉取 5 项核心指标",
      summary: "支持按指标代码、期间类型、期间、单位与是否含合计行分页查询",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        {
          name: "indicator_code",
          label: "indicator_code",
          options: [
            "",
            "SHOULD_TENDER_PROJECT_COUNT",
            "SHOULD_TENDER_AMOUNT_WAN",
            "FRAGMENTED_PROJECT_COUNT",
            "FRAGMENTED_AMOUNT_WAN",
            "FRAGMENTED_AMOUNT_RATIO",
          ],
        },
        { name: "period_type", label: "period_type", options: ["", "MONTH", "YEAR"] },
        { name: "period_key", label: "period_key", placeholder: "如 2026 或 2026-03" },
        { name: "unit", label: "unit" },
        { name: "include_total", label: "include_total", options: ["true", "false"], default: "true" },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "get_task_alerts",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/alerts",
      title: "分页拉取预警明细",
      summary: "支持按规则、子规则、单位、期间、类别、分组键、供应商、关键字及排序分页",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "rule_code", label: "rule_code", options: ["", "SHOULD_TENDER", "FRAGMENTED_PURCHASE"] },
        { name: "sub_rule", label: "sub_rule", options: ["", "R0", "R1", "R2", "R3"] },
        { name: "unit", label: "unit" },
        { name: "period", label: "period", placeholder: "YYYY 或 YYYY-MM" },
        { name: "category", label: "category", options: ["", "货物", "服务", "工程"] },
        { name: "group_id", label: "group_id", placeholder: "如 GRP-0001" },
        { name: "group_key", label: "group_key" },
        { name: "supplier", label: "supplier" },
        { name: "keyword", label: "keyword" },
        { name: "sort_by", label: "sort_by", options: ["business_date", "deal_amount", "budget_amount", "window_total"], default: "business_date" },
        { name: "sort_order", label: "sort_order", options: ["desc", "asc"], default: "desc" },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "get_task_groups",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/groups",
      title: "分页拉取疑点分组",
      summary: "按单位/规则/匹配方式/最低金额筛选并排序疑点聚类分组",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "unit", label: "unit" },
        { name: "category", label: "category", options: ["", "货物", "服务", "工程"] },
        { name: "rule", label: "rule", options: ["", "R0", "R1", "R2", "R3"] },
        { name: "match_method", label: "match_method", options: ["", "exact", "prototype", "vector_cluster", "raw", "bigram"] },
        { name: "min_total", label: "min_total", placeholder: "如 50000" },
        { name: "period", label: "period" },
        { name: "keyword", label: "keyword" },
        { name: "include_projects", label: "include_projects", options: ["false", "true"], default: "false" },
        { name: "sort_by", label: "sort_by", options: ["total", "peak_window_total", "project_count", "window_start"], default: "total" },
        { name: "sort_order", label: "sort_order", options: ["desc", "asc"], default: "desc" },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "get_task_quality",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/quality",
      title: "获取数据质量汇总",
      summary: "查看规则排除、数据异常、数据补全和规则提示汇总（可选附带明细）",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "source_name", label: "source_name" },
        { name: "issue_type", label: "issue_type", options: ["", "数据异常", "规则排除", "数据补全", "规则提示"] },
        { name: "include_details", label: "include_details", options: ["false", "true"], default: "false" },
      ],
    },
    {
      id: "get_task_quality_details",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/quality/details",
      title: "分页拉取质量明细",
      summary: "分页查看逐行数据质量记录（含 Excel 行号、编号、单位、原因）",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "source_name", label: "source_name" },
        { name: "issue_type", label: "issue_type", options: ["", "数据异常", "规则排除", "数据补全", "规则提示"] },
        { name: "reason", label: "reason" },
        { name: "unit", label: "unit" },
        { name: "keyword", label: "keyword" },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "get_task_name_samples",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/name-samples",
      title: "分页拉取名称提取审计",
      summary: "审计全部有效零星采购记录的名称提取、归一结果、匹配方式与相似度得分",
      mode: "json",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "unit", label: "unit" },
        { name: "period", label: "period" },
        { name: "category", label: "category", options: ["", "货物", "服务", "工程"] },
        { name: "match_method", label: "match_method", options: ["", "exact", "prototype", "raw"] },
        { name: "canonical_name", label: "canonical_name" },
        { name: "keyword", label: "keyword" },
        { name: "page", label: "page", default: "1" },
        { name: "page_size", label: "page_size", default: "20" },
      ],
    },
    {
      id: "export_excel",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/exports/excel",
      title: "下载 8-Sheet Excel",
      summary: "从内存 BytesIO 动态过滤并流式渲染下载完整 8-Sheet 巡查报告",
      mode: "binary",
      filename: "风险巡查结果.xlsx",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "period", label: "period", placeholder: "YYYY 或 YYYY-MM" },
        { name: "unit", label: "unit" },
      ],
    },
    {
      id: "export_jsonl",
      group: "结果与导出",
      method: "GET",
      path: "/api/v1/tasks/{task_id}/exports/jsonl",
      title: "下载 alerts.jsonl",
      summary: "从内存流式导出 NDJSON 预警行文件",
      mode: "binary",
      filename: "alerts.jsonl",
      pathParams: [{ name: "task_id", default: "latest" }],
      queryParams: [
        { name: "period", label: "period" },
        { name: "unit", label: "unit" },
        { name: "rule_code", label: "rule_code", options: ["", "SHOULD_TENDER", "FRAGMENTED_PURCHASE"] },
      ],
    },

    /* -------- 4. 系统与配置 -------- */
    {
      id: "health",
      group: "系统与配置",
      method: "GET",
      path: "/api/v1/health",
      title: "组件健康探活",
      summary: "查看活跃任务数、缓存任务数、TTL、上传槽位及当前语义模型信息",
      mode: "json",
    },
    {
      id: "get_uploads",
      group: "系统与配置",
      method: "GET",
      path: "/api/v1/uploads",
      title: "查看上传槽位文件",
      summary: "检查 --upload-dir 中两份固定 Excel 槽位的存在状态与元信息",
      mode: "json",
    },
    {
      id: "get_config",
      group: "系统与配置",
      method: "GET",
      path: "/api/v1/config",
      title: "获取生效规则配置",
      summary: "读取服务端当前加载的完整规则、词典与列映射配置",
      mode: "json",
    },
    {
      id: "validate_config",
      group: "系统与配置",
      method: "POST",
      path: "/api/v1/config/validate",
      title: "校验规则配置片段",
      summary: "将配置片段深度合并到当前配置后校验合法性（不落盘修改）",
      mode: "json",
      sampleBody: {
        config: {
          fragmented_purchase: { threshold: 60000 },
        },
      },
    },
  ];

  function resolveUrl(ep, pathValues, queryValues) {
    let url = ep.path;
    for (const p of ep.pathParams || []) {
      const val = (pathValues && pathValues[p.name]) || p.default || "";
      url = url.replace(`{${p.name}}`, encodeURIComponent(val));
    }
    const sp = new URLSearchParams();
    for (const q of ep.queryParams || []) {
      const val = queryValues ? queryValues[q.name] : q.default;
      if (val !== undefined && val !== null && String(val).trim() !== "") {
        sp.append(q.name, String(val).trim());
      }
    }
    const qsText = sp.toString();
    return qsText ? `${url}?${qsText}` : url;
  }

  function generateCodeSnippets(ep, stateValues) {
    const base = window.location.origin && window.location.origin !== "null"
      ? window.location.origin
      : "http://127.0.0.1:8000";
    const relUrl = resolveUrl(ep, stateValues.path, stateValues.query);
    const fullUrl = `${base}${relUrl}`;
    const m = ep.method;

    /* ---- 1. curl ---- */
    let curl = "";
    if (ep.mode === "multipart") {
      const lines = [`curl -X POST "${fullUrl}" \\`];
      for (const f of ep.fileFields || []) {
        const fname = stateValues.files?.[f.name]?.name || `${f.name}.xlsx`;
        lines.push(`  -F "${f.name}=@${fname}" \\`);
      }
      for (const field of ep.formFields || []) {
        const v = stateValues.form?.[field.name];
        if (v !== undefined && String(v).trim() !== "") {
          lines.push(`  -F "${field.name}=${String(v).replace(/"/g, '\\"')}" \\`);
        }
      }
      lines[lines.length - 1] = lines[lines.length - 1].replace(/ \\$/, "");
      curl = lines.join("\n");
    } else if (ep.mode === "sse") {
      curl = `curl -N "${fullUrl}"`;
    } else if (ep.mode === "binary") {
      curl = `curl -f -L "${fullUrl}" -o "${ep.filename || "output.bin"}"`;
    } else if (m === "POST") {
      const bodyStr = (stateValues.jsonBody || JSON.stringify(ep.sampleBody || {}, null, 2)).trim();
      curl = `curl -X POST "${fullUrl}" \\\n  -H "Content-Type: application/json" \\\n  -d '${bodyStr.replace(/'/g, "'\\''")}'`;
    } else {
      curl = `curl -X ${m} "${fullUrl}"`;
    }

    /* ---- 2. Python (httpx) ---- */
    let py = `import httpx\n\n`;
    if (ep.mode === "multipart") {
      const formDict = {};
      for (const f of ep.formFields || []) {
        const v = stateValues.form?.[f.name];
        if (v !== undefined && String(v).trim() !== "") formDict[f.name] = String(v);
      }
      const plName = stateValues.files?.project_ledger?.name || "project_ledger.xlsx";
      const spName = stateValues.files?.small_purchase?.name || "small_purchase.xlsx";
      py += `with httpx.Client(timeout=60.0) as client:\n`;
      py += `    with open("${plName}", "rb") as f1, open("${spName}", "rb") as f2:\n`;
      py += `        resp = client.post(\n`;
      py += `            "${fullUrl}",\n`;
      py += `            files={"project_ledger": f1, "small_purchase": f2},\n`;
      py += `            data=${JSON.stringify(formDict, null, 12).replace(/^}$/m, "            }")},\n`;
      py += `        )\n    resp.raise_for_status()\n    print(resp.json())`;
    } else if (ep.mode === "sse") {
      py += `with httpx.Client(timeout=None) as client:\n`;
      py += `    with client.stream("GET", "${fullUrl}") as resp:\n`;
      py += `        for line in resp.iter_lines():\n            if line:\n                print(line)`;
    } else if (ep.mode === "binary") {
      py += `resp = httpx.get("${fullUrl}", timeout=60.0)\nresp.raise_for_status()\n`;
      py += `with open("${ep.filename || "output.bin"}", "wb") as f:\n    f.write(resp.content)`;
    } else if (m === "POST") {
      const bodyStr = (stateValues.jsonBody || JSON.stringify(ep.sampleBody || {}, null, 2)).trim();
      py += `payload = ${bodyStr}\n`;
      py += `resp = httpx.post("${fullUrl}", json=payload, timeout=60.0)\n`;
      py += `resp.raise_for_status()\nprint(resp.json())`;
    } else {
      py += `resp = httpx.request("${m}", "${fullUrl}", timeout=30.0)\n`;
      py += `resp.raise_for_status()\nprint(resp.json())`;
    }

    /* ---- 3. Java (RestTemplate) ---- */
    let java = `RestTemplate rest = new RestTemplate();\n`;
    if (ep.mode === "multipart") {
      java =
        `HttpHeaders headers = new HttpHeaders();\nheaders.setContentType(MediaType.MULTIPART_FORM_DATA);\n` +
        `MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();\n` +
        `body.add("project_ledger", new FileSystemResource("${stateValues.files?.project_ledger?.name || "project_ledger.xlsx"}"));\n` +
        `body.add("small_purchase", new FileSystemResource("${stateValues.files?.small_purchase?.name || "small_purchase.xlsx"}"));\n`;
      for (const f of ep.formFields || []) {
        const v = stateValues.form?.[f.name];
        if (v !== undefined && String(v).trim() !== "") {
          java += `body.add("${f.name}", "${String(v).replace(/"/g, '\\"')}");\n`;
        }
      }
      java += `ResponseEntity<Map> resp = rest.postForEntity("${fullUrl}", new HttpEntity<>(body, headers), Map.class);\nSystem.out.println(resp.getBody());`;
    } else if (ep.mode === "binary") {
      java += `byte[] bytes = rest.getForObject("${fullUrl}", byte[].class);\nFiles.write(Path.of("${ep.filename || "output.bin"}"), bytes);`;
    } else if (m === "POST") {
      const escaped = (stateValues.jsonBody || JSON.stringify(ep.sampleBody || {})).replace(/"/g, '\\"').replace(/\n/g, "");
      java += `HttpHeaders headers = new HttpHeaders();\nheaders.setContentType(MediaType.APPLICATION_JSON);\n`;
      java += `String jsonBody = "${escaped}";\n`;
      java += `ResponseEntity<Map> resp = rest.postForEntity("${fullUrl}", new HttpEntity<>(jsonBody, headers), Map.class);\nSystem.out.println(resp.getBody());`;
    } else if (m === "DELETE") {
      java += `rest.delete("${fullUrl}");`;
    } else {
      java += `ResponseEntity<Map> resp = rest.getForEntity("${fullUrl}", Map.class);\nSystem.out.println(resp.getBody());`;
    }

    return { curl, python: py, java };
  }

  window.RiskApiCatalog = {
    ENDPOINTS,
    SAMPLE_JSON_BODY,
    resolveUrl,
    generateCodeSnippets,
  };
})();
