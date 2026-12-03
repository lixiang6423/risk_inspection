/* 风险巡查计算组件 · 主控制台脚本（原生 JS，零外部依赖，全 DOM textContent 防 XSS） */
"use strict";

const API = "/api/v1";
const STAGES = [
  { key: "QUEUED", label: "入队" },
  { key: "LOADING_EXCEL", label: "读取台账" },
  { key: "CLEANING", label: "数据清洗" },
  { key: "SHOULD_TENDER", label: "应招未招" },
  { key: "SEMANTIC_NAMING", label: "语义归一" },
  { key: "FRAGMENTED_RULE", label: "拆单聚类" },
  { key: "AGGREGATING", label: "指标聚合" },
  { key: "SUCCESS", label: "完成" },
];

const state = {
  taskId: null,
  resultKept: true,
  lastKeep: false,
  eventSource: null,
  pollTimer: null,
  tab: "alerts",
  page: 1,
  pageSize: 20,
  tabFilters: {},
  logs: [],
  lastSummaryPayload: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/* ---------------- 安全 DOM 工具 ---------------- */
function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (k === "style") node.setAttribute("style", v);
      else node.setAttribute(k, v === true ? "" : v);
    }
  }
  for (const child of [].concat(children ?? [])) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

function fmtNum(v, digits = 2) {
  if (v === null || v === undefined || v === "") return "";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtInt(v) { return v === null || v === undefined ? "" : Number(v).toLocaleString("zh-CN"); }
function fmtDate(v) { return v ? String(v).replace("T", " ").replace(/:00$/, "") : ""; }

function toast(msg, type = "") {
  const t = el("div", { class: `toast ${type}`, text: msg });
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), type === "err" ? 6000 : 3500);
}

async function copyText(text) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制到剪贴板", "ok");
  } catch (_) {
    toast("复制失败，请手动选取复制", "err");
  }
}

/** 纯 DOM 词法高亮 JSON（无 innerHTML，绝对安全） */
function renderJsonHighlight(obj) {
  const pre = el("pre", { class: "json-view" });
  const text = typeof obj === "string" ? obj : JSON.stringify(obj, null, 2);
  const re = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  let last = 0;
  let m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) pre.appendChild(document.createTextNode(text.slice(last, m.index)));
    const token = m[0];
    if (m[1]) {
      const cls = m[2] ? "tok-key" : "tok-str";
      pre.appendChild(el("span", { class: cls, text: m[1] }));
      if (m[2]) pre.appendChild(document.createTextNode(m[2]));
    } else if (m[3]) {
      pre.appendChild(el("span", { class: m[3] === "null" ? "tok-null" : "tok-bool", text: token }));
    } else {
      pre.appendChild(el("span", { class: "tok-num", text: token }));
    }
    last = re.lastIndex;
  }
  if (last < text.length) pre.appendChild(document.createTextNode(text.slice(last)));
  return pre;
}

function qs(params) {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.append(k, v);
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

function addLog(entry) {
  state.logs.unshift({ time: new Date().toLocaleTimeString(), ...entry });
  state.logs = state.logs.slice(0, 50);
  if ($("#view-logs").classList.contains("active")) renderLogs();
}

async function api(method, path, body, { silent = false } = {}) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const started = performance.now();
  let resp, text = "", json = null;
  try {
    resp = await fetch(path, opts);
    text = await resp.text();
    try { json = JSON.parse(text); } catch (_) { json = null; }
  } catch (err) {
    addLog({ method, path, status: 0, ms: Math.round(performance.now() - started), code: "-", body: String(err) });
    if (!silent) toast(`网络错误：${err}`, "err");
    throw err;
  }
  const ms = Math.round(performance.now() - started);
  addLog({
    method,
    path,
    status: resp.status,
    ms,
    code: json ? json.code : "-",
    body: text.slice(0, 5120),
    jsonBody: body instanceof FormData || body === undefined ? undefined : body,
  });
  if (!resp.ok || !json || json.code !== 0) {
    const msg = json ? `[${json.code}] ${json.message}` : `HTTP ${resp.status}`;
    if (!silent) toast(msg, "err");
    const e = new Error(msg);
    e.status = resp.status;
    e.payload = json;
    throw e;
  }
  return { status: resp.status, data: json.data };
}

function setTaskId(id, kept = true) {
  state.taskId = id;
  state.resultKept = kept;
  $("#current-task-id").textContent = id || "—";
  if (id) $("#res-task-id").value = id;
}

function showView(name) {
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
  if (name === "tasks") loadTasks();
  if (name === "logs") renderLogs();
}

/* ---------------- 详情抽屉 ---------------- */
function openDrawer(title, summaryPairs, rawObj) {
  $("#drawer-title").textContent = title;
  const sum = clear($("#drawer-summary"));
  if (summaryPairs && summaryPairs.length) {
    const tbl = el("table", { class: "kv", style: "margin-bottom:14px" });
    for (const [k, v] of summaryPairs) {
      tbl.appendChild(el("tr", null, [el("td", { text: k }), el("td", { text: v ?? "—" })]));
    }
    sum.appendChild(tbl);
  }
  const jsonNode = $("#drawer-json");
  const highlighted = renderJsonHighlight(rawObj);
  jsonNode.replaceWith(highlighted);
  highlighted.id = "drawer-json";
  $("#detail-drawer").classList.remove("hidden");
  $("#drawer-copy").onclick = () => copyText(typeof rawObj === "string" ? rawObj : JSON.stringify(rawObj, null, 2));
}

function closeDrawer() {
  $("#detail-drawer").classList.add("hidden");
}

/* ---------------- 健康检查与槽位 ---------------- */
async function refreshHealth() {
  try {
    const { data } = await api("GET", `${API}/health`, undefined, { silent: true });
    $("#health-dot").className = "dot ok";
    $("#health-text").textContent = `在线 · ${data.semantic_provider} · 缓存 ${data.cached_tasks} · TTL ${data.ttl_seconds}s`;
    const badge = $("#active-task-badge");
    if (data.active_tasks > 0) {
      badge.textContent = String(data.active_tasks);
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
    renderSlots(data.uploads);
  } catch (_) {
    $("#health-dot").className = "dot err";
    $("#health-text").textContent = "服务不可用";
  }
}

function renderSlots(slots) {
  for (const key of ["project_ledger", "small_purchase"]) {
    const s = slots?.[key];
    const node = $(`#slot-${key}`);
    if (!node) continue;
    node.textContent = s && s.exists
      ? `已保存槽位：${s.original_filename}（${fmtInt(s.size_bytes)} B · ${fmtDate(s.updated_at)}）`
      : "已保存槽位：暂无文件";
  }
}

async function refreshSlots() {
  const { data } = await api("GET", `${API}/uploads`);
  renderSlots(data.slots);
}

/* ---------------- 拖拽上传区 ---------------- */
function bindDropzones() {
  for (const dz of $$(".dropzone")) {
    const slot = dz.dataset.slot;
    const input = dz.querySelector('input[type="file"]');
    const badge = $(`#file-badge-${slot}`);
    const syncBadge = () => {
      const f = input.files && input.files[0];
      if (f) {
        dz.classList.add("selected");
        badge.textContent = `已选择：${f.name}（${fmtInt(f.size)} B）`;
        badge.classList.remove("hidden");
      } else {
        dz.classList.remove("selected");
        badge.classList.add("hidden");
      }
    };
    input.addEventListener("change", syncBadge);
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      if (e.dataTransfer?.files?.length) {
        input.files = e.dataTransfer.files;
        syncBadge();
      }
    });
  }
}

/* ---------------- 进度追踪与 8 阶段步进器 ---------------- */
function stopTracking() {
  if (state.eventSource) { state.eventSource.close(); state.eventSource = null; }
  if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
}

function renderStepper(p) {
  const box = clear($("#progress-stepper"));
  const reached = new Set((p.stage_history || []).map((h) => h.stage));
  const curIdx = STAGES.findIndex((s) => s.key === p.stage);
  STAGES.forEach((s, idx) => {
    let cls = "step-node";
    let icon = String(idx + 1);
    if (p.status === "FAILED" && s.key === p.stage) { cls += " fail"; icon = "!"; }
    else if (p.status === "SUCCESS" || (curIdx > idx && reached.has(s.key)) || (s.key !== p.stage && reached.has(s.key))) {
      cls += " done"; icon = "✓";
    } else if (s.key === p.stage) {
      cls += " active";
    }
    box.appendChild(el("div", { class: cls }, [el("span", { class: "step-dot", text: icon }), el("span", { text: s.label })]));
  });
}

function renderProgress(p) {
  $("#progress-card").classList.remove("hidden");
  const bar = $("#progress-bar");
  bar.style.width = `${p.progress}%`;
  bar.className = "progress-bar" + (p.status === "FAILED" ? " fail" : p.status === "SUCCESS" ? " done" : "");
  $("#progress-pct").textContent = `${p.progress}%`;
  $("#progress-stage").textContent = `[${p.status}] ${p.stage_label}`;
  $("#progress-message").textContent = p.error_message || p.message || "";
  renderStepper(p);

  const mt = clear($("#progress-metrics"));
  const metrics = { ...p.metrics, elapsed_ms: p.elapsed_ms, callback_status: p.callback_status };
  for (const [k, v] of Object.entries(metrics)) {
    mt.appendChild(el("tr", null, [el("td", { text: k }), el("td", { text: typeof v === "object" ? JSON.stringify(v) : String(v) })]));
  }
  const ol = clear($("#progress-history"));
  for (const h of p.stage_history || []) {
    ol.appendChild(el("li", null, [
      el("b", { text: `${h.progress}% ` }), `${h.stage_label}（${h.stage}）`,
      el("span", { class: "ms", text: ` · ${h.at.slice(11)} · +${h.elapsed_ms}ms` }),
    ]));
  }
}

function onTerminal(p) {
  stopTracking();
  renderProgress(p);
  if (p.status === "SUCCESS") {
    toast(`分析完成：${p.message}`, "ok");
    showView("results");
    loadResults();
  } else {
    toast(`任务失败：${p.error_message}`, "err");
  }
  refreshHealth();
}

function trackTask(taskId) {
  stopTracking();
  $("#progress-mode").textContent = "SSE 实时推送";
  try {
    const es = new EventSource(`${API}/tasks/${encodeURIComponent(taskId)}/events`);
    state.eventSource = es;
    const handle = (evt) => {
      const p = JSON.parse(evt.data);
      if (p.status === "SUCCESS" || p.status === "FAILED") onTerminal(p);
      else renderProgress(p);
    };
    es.addEventListener("progress", handle);
    es.addEventListener("done", handle);
    es.onerror = () => {
      if (!state.eventSource) return;
      es.close(); state.eventSource = null;
      startPolling(taskId);
    };
  } catch (_) {
    startPolling(taskId);
  }
}

function startPolling(taskId) {
  if (state.pollTimer) return;
  $("#progress-mode").textContent = "轮询 /progress";
  state.pollTimer = setInterval(async () => {
    try {
      const { data } = await api("GET", `${API}/tasks/${encodeURIComponent(taskId)}/progress`, undefined, { silent: true });
      if (data.status === "SUCCESS" || data.status === "FAILED") onTerminal(data);
      else renderProgress(data);
    } catch (e) {
      stopTracking();
      toast(`进度查询失败：${e.message}`, "err");
    }
  }, 800);
}

async function submitUpload(evt) {
  evt.preventDefault();
  const form = evt.target;
  const fd = new FormData();
  const pl = form.project_ledger.files[0];
  const sp = form.small_purchase.files[0];
  if (pl) fd.append("project_ledger", pl);
  if (sp) fd.append("small_purchase", sp);
  for (const name of ["async_mode", "reuse_existing", "keep_in_memory", "callback_include_result"]) {
    fd.append(name, form[name].checked ? "true" : "false");
  }
  for (const name of ["use_semantic", "period", "unit", "sections", "callback_url", "config_override"]) {
    const v = form[name].value.trim();
    if (v) fd.append(name, v);
  }
  state.lastKeep = form.keep_in_memory.checked;
  const btn = $("#upload-submit");
  btn.disabled = true;
  btn.textContent = form.async_mode.checked ? "提交中…" : "同步计算中…";
  try {
    const { status, data } = await api("POST", `${API}/tasks`, fd);
    if (status === 202) {
      setTaskId(data.task_id, true);
      renderProgress(data);
      trackTask(data.task_id);
      toast(`任务已提交：${data.task_id}`, "ok");
    } else {
      stopTracking();
      renderProgress(data);
      setTaskId(data.task_id, state.lastKeep);
      toast(`同步分析完成，耗时 ${data.elapsed_ms}ms`, "ok");
      showView("results");
      renderResultPayload(data.result);
      if (!state.lastKeep) {
        toast("同步结果未在服务端保留，分页与导出不可用", "");
        clear($("#tab-table")).appendChild(el("tr", null, el("td", { class: "empty", text: "未勾选 keep_in_memory，请勾选或改用异步模式后分页查询。" })));
        clear($("#tab-pager"));
      } else {
        loadTab();
      }
    }
    refreshSlots().catch(() => {});
  } catch (_) { /* toast 已提示 */ } finally {
    btn.disabled = false;
    btn.textContent = "提交分析";
  }
}

/* ---------------- 结果驾驶舱 ---------------- */
function resultParams() {
  return {
    taskId: ($("#res-task-id").value.trim() || state.taskId || "latest"),
    period: $("#res-period").value.trim(),
    unit: $("#res-unit").value.trim(),
  };
}

async function loadResults() {
  const { taskId, period, unit } = resultParams();
  try {
    const { data } = await api("GET", `${API}/tasks/${encodeURIComponent(taskId)}/result${qs({ sections: "summary", period, unit })}`);
    if (data.run?.run_id) setTaskId(data.run.run_id, true);
    state.lastSummaryPayload = data;
    renderResultPayload(data);
    state.page = 1;
    loadTab();
  } catch (_) { /* toast 已提示 */ }
}

function renderDonut(ratio) {
  const box = clear($("#ratio-donut"));
  const pct = Math.max(0, Math.min(100, Number(ratio) || 0));
  const r = 48;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - pct / 100);
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 120 120");
  svg.setAttribute("width", "124");
  svg.setAttribute("height", "124");
  const bg = document.createElementNS(svgNS, "circle");
  bg.setAttribute("cx", "60"); bg.setAttribute("cy", "60"); bg.setAttribute("r", String(r));
  bg.setAttribute("fill", "none"); bg.setAttribute("stroke", "#e2e8f0"); bg.setAttribute("stroke-width", "11");
  const fg = document.createElementNS(svgNS, "circle");
  fg.setAttribute("cx", "60"); fg.setAttribute("cy", "60"); fg.setAttribute("r", String(r));
  fg.setAttribute("fill", "none"); fg.setAttribute("stroke", "#2563eb"); fg.setAttribute("stroke-width", "11");
  fg.setAttribute("stroke-linecap", "round");
  fg.setAttribute("stroke-dasharray", c.toFixed(2));
  fg.setAttribute("stroke-dashoffset", offset.toFixed(2));
  fg.setAttribute("transform", "rotate(-90 60 60)");
  svg.append(bg, fg);
  box.append(svg, el("div", { class: "donut-center" }, [el("b", { text: `${fmtNum(pct)}%` }), el("span", { text: "疑点占比" })]));
}

function renderResultPayload(data) {
  if (!data) return;
  state.lastSummaryPayload = data;
  const s = data.summary;
  const mainBox = clear($("#kpis-main"));
  const subBox = clear($("#kpis-sub"));

  if (s) {
    const k = s.kpis;
    const primary = [
      { cls: "danger", label: "应招未招项目数", val: fmtInt(k.should_tender_count), unit: "个", sub: `概算合计 ${fmtNum(k.should_tender_amount_wan)} 万元` },
      { cls: "warn", label: "疑点零星采购项目数", val: fmtInt(k.fragmented_count), unit: "个", sub: `概算合计 ${fmtNum(k.fragmented_amount_wan)} 万元` },
      { cls: "", label: "疑点分组数", val: fmtInt(k.group_count), unit: "组", sub: `疑点占比 ${fmtNum(k.fragmented_amount_ratio)}%` },
      { cls: "info", label: "名称提取样本", val: fmtInt(k.name_sample_count), unit: "条", sub: `成交合计 ${fmtNum(k.fragmented_deal_amount_wan)} 万元` },
    ];
    for (const item of primary) {
      mainBox.appendChild(el("div", { class: `kpi-card ${item.cls}` }, [
        el("div", { class: "kpi-label", text: item.label }),
        el("div", { class: "kpi-val" }, [item.val, el("span", { class: "unit", text: item.unit })]),
        el("div", { class: "kpi-sub", text: item.sub }),
      ]));
    }

    const secondary = [
      ["应招未招金额", `${fmtNum(k.should_tender_amount_wan)} 万元`],
      ["疑点概算金额", `${fmtNum(k.fragmented_amount_wan)} 万元`],
      ["疑点成交金额", `${fmtNum(k.fragmented_deal_amount_wan)} 万元`],
      ["数据质量问题", `${fmtInt(k.quality_issue_total)} 条`],
    ];
    if (data.run) {
      secondary.push(["数据源", `${data.run.source_files.project_ledger || "—"} / ${data.run.source_files.small_purchase || "—"}`]);
    }
    for (const [label, val] of secondary) {
      subBox.appendChild(el("div", { class: "kpi-mini" }, [
        el("span", { class: "label", text: label }),
        el("span", { class: "val", text: val }),
      ]));
    }
    renderDonut(k.fragmented_amount_ratio);
    renderSubRule(s.by_sub_rule || []);
    renderTopUnits(s.top_units || []);
  }
}

function renderSubRule(rows) {
  const box = clear($("#subrule-chart"));
  const max = Math.max(1, ...rows.map((r) => r.alert_count));
  const desc = { R0: "单笔超限", R1: "货物同标的", R2: "工程/服务同标的", R3: "同供应商近似名称" };
  for (const r of rows) {
    box.appendChild(el("div", { class: "bar-row", title: desc[r.rule] || "" }, [
      el("span", { class: "badge info", text: r.rule }),
      el("div", { class: "bar-track" }, el("div", { class: "bar-fill", style: `width:${(r.alert_count / max) * 100}%` })),
      el("span", { style: "color:var(--text-secondary)", text: `${fmtInt(r.alert_count)} 条 · ${fmtInt(r.group_count)} 组 · ${fmtNum(r.deal_amount_wan)} 万` }),
    ]));
  }
  if (!rows.length) box.appendChild(el("div", { class: "empty", text: "无数据" }));
}

function renderTopUnits(rows) {
  renderTable($("#top-units"), [
    { key: "unit_name", title: "单位", render: (r, idx) => el("span", null, [el("span", { class: "badge", text: String(idx + 1), style: "margin-right:6px" }), r.unit_name]) },
    { key: "should_tender_count", title: "应招未招", num: true, fmt: fmtInt },
    { key: "fragmented_count", title: "疑点数", num: true, fmt: fmtInt },
    { key: "total_risk_amount_wan", title: "风险金额(万)", num: true, fmt: fmtNum },
  ], rows);
}

function renderTable(table, columns, rows, onRowClick) {
  clear(table);
  const thead = el("thead", null, el("tr", null, columns.map((c) => el("th", { class: c.num ? "num" : "", text: c.title }))));
  const tbody = el("tbody");
  if (!rows.length) {
    tbody.appendChild(el("tr", null, el("td", { class: "empty", colspan: columns.length, text: "暂无数据" })));
  }
  rows.forEach((row, idx) => {
    const tr = el("tr", { class: onRowClick ? "clickable" : "" });
    for (const c of columns) {
      const raw = row[c.key];
      const td = el("td", { class: c.num ? "num" : c.wrap ? "wrap" : "" });
      if (c.render) {
        const content = c.render(row, idx);
        td.appendChild(content instanceof Node ? content : document.createTextNode(content ?? ""));
      } else {
        td.textContent = c.fmt ? c.fmt(raw) : Array.isArray(raw) ? raw.join("、") : raw ?? "";
      }
      tr.appendChild(td);
    }
    if (onRowClick) tr.addEventListener("click", () => onRowClick(row));
    tbody.appendChild(tr);
  });
  table.append(thead, tbody);
}

const RULE_BADGE_MAP = { R0: "err", R1: "info", R2: "warn", R3: "" };
const METHOD_BADGE_MAP = { exact: "ok", prototype: "info", vector_cluster: "warn", raw: "" };

const TABS = {
  alerts: {
    path: "alerts",
    filters: [
      { name: "rule_code", label: "规则", options: ["", "SHOULD_TENDER", "FRAGMENTED_PURCHASE"] },
      { name: "sub_rule", label: "子规则", options: ["", "R0", "R1", "R2", "R3"] },
      { name: "category", label: "类别", options: ["", "货物", "服务", "工程"] },
      { name: "group_id", label: "分组编号" },
      { name: "group_key", label: "分组键" },
      { name: "supplier", label: "供应商" },
      { name: "keyword", label: "关键字" },
      { name: "sort_by", label: "排序", options: ["business_date", "deal_amount", "budget_amount", "window_total"] },
      { name: "sort_order", label: "顺序", options: ["desc", "asc"] },
    ],
    columns: [
      { key: "alert_type", title: "类型", render: (r) => el("span", { class: `badge ${r.rule_code === "SHOULD_TENDER" ? "err" : "warn"}`, text: r.alert_type }) },
      { key: "group_id", title: "分组编号", render: (r) => r.group_id ? el("code", { text: r.group_id }) : "—" },
      { key: "sub_rule", title: "子规则", render: (r) => r.sub_rule ? el("span", { class: `badge ${RULE_BADGE_MAP[r.sub_rule] || ""}`, text: r.sub_rule }) : "—" },
      { key: "matched_rules", title: "命中规则" },
      { key: "period_key", title: "期间" },
      { key: "unit_name", title: "单位" },
      { key: "project_id", title: "编号" },
      { key: "project_name", title: "项目名称", wrap: true },
      { key: "category", title: "类别" },
      { key: "supplier_name", title: "供应商", wrap: true },
      { key: "budget_amount", title: "概算(元)", num: true, fmt: fmtNum },
      { key: "deal_amount", title: "成交(元)", num: true, fmt: fmtNum },
      { key: "window_total", title: "窗口合计(元)", num: true, fmt: fmtNum },
      { key: "window_project_count", title: "笔数", num: true },
    ],
    detailTitle: (r) => `预警详情 · ${r.project_id}`,
    detailPairs: (r) => [
      ["预警编号 / 分组", `${r.alert_key}${r.group_id ? " / " + r.group_id : ""}`],
      ["类型 / 规则", `${r.alert_type}（${r.matched_rules || r.sub_rule || "—"}）`],
      ["单位 / 期间", `${r.unit_name} / ${r.period_key}`],
      ["项目名称", r.project_name],
      ["风险描述", r.risk_description],
    ],
  },
  groups: {
    path: "groups",
    accordion: true,
    filters: [
      { name: "category", label: "类别", options: ["", "货物", "服务", "工程"] },
      { name: "rule", label: "规则", options: ["", "R0", "R1", "R2", "R3"] },
      { name: "match_method", label: "匹配方式", options: ["", "exact", "prototype", "vector_cluster", "raw", "bigram"] },
      { name: "min_total", label: "最低合计" },
      { name: "keyword", label: "关键字" },
      { name: "sort_by", label: "排序", options: ["total", "peak_window_total", "project_count", "window_start"] },
      { name: "sort_order", label: "顺序", options: ["desc", "asc"] },
    ],
    columns: [
      {
        key: "group_id",
        title: "分组编号",
        render: (r) => el("span", { style: "white-space:nowrap" }, [
          el("span", { class: "caret", text: "▸" }),
          el("code", { text: r.group_id || "—" }),
        ]),
      },
      { key: "unit_name", title: "承办单位" },
      {
        key: "categories",
        title: "类别",
        render: (r) => el("div", { class: "pill-list" }, (r.categories || []).map((c) => el("span", { class: "badge", text: c }))),
      },
      {
        key: "rules",
        title: "命中规则",
        render: (r) => el("div", { class: "pill-list" }, (r.rules || [r.rule]).filter(Boolean).map((rl) =>
          el("span", { class: `badge ${RULE_BADGE_MAP[rl] || ""}`, text: rl })
        )),
      },
      {
        key: "item_name",
        title: "零星采购分组主题",
        wrap: true,
        render: (r) => el("div", null, [
          el("div", { text: r.item_name }),
          el("div", { class: "sub-metric", text: `匹配：${r.match_method || "—"}（${fmtNum(r.min_similarity, 4) || "—"}） · 合并 ${r.window_count || 1} 个窗口` }),
        ]),
      },
      {
        key: "suppliers",
        title: "涉及供应商",
        wrap: true,
        render: (r) => {
          const sups = r.suppliers || (r.supplier_name ? [r.supplier_name] : []);
          if (!sups.length) return "—";
          if (sups.length === 1) return sups[0];
          return `${sups[0]} 等${sups.length}家`;
        },
      },
      {
        key: "date_start",
        title: "时间跨度",
        render: (r) => el("span", { style: "white-space:nowrap", text: `${fmtDate(r.date_start || r.window_start).slice(0, 10)} ~ ${fmtDate(r.date_end || r.window_end).slice(0, 10)}` }),
      },
      { key: "project_count", title: "采购笔数", num: true, fmt: fmtInt },
      {
        key: "total",
        title: "整组成交(元)",
        num: true,
        render: (r) => el("div", null, [
          el("div", { style: "font-weight:600", text: fmtNum(r.total) }),
          el("div", { class: "sub-metric", text: `峰值6月 ${fmtNum(r.peak_window_total ?? r.total)} (${r.peak_window_count ?? r.project_count}笔)` }),
        ]),
      },
      {
        key: "ops",
        title: "操作",
        render: (row) => el("span", { style: "white-space:nowrap" }, [
          el("span", {
            class: "link",
            text: "查看预警",
            onclick: (e) => { e.stopPropagation(); drillToAlerts(row.group_id); },
          }),
          " · ",
          el("span", {
            class: "link",
            text: "详情",
            onclick: (e) => {
              e.stopPropagation();
              openDrawer(TABS.groups.detailTitle(row), TABS.groups.detailPairs(row), row);
            },
          }),
        ]),
      },
    ],
    detailTitle: (r) => `疑点零星采购组 · ${r.group_id || r.item_name}`,
    detailPairs: (r) => [
      ["分组编号", r.group_id || "—"],
      ["单位 / 规则", `${r.unit_name} / ${r.matched_rules || r.rule}`],
      ["类别 / 供应商", `${(r.categories || []).join("、") || "—"} / ${(r.suppliers || []).length} 家`],
      ["整组去重统计", `${r.project_count} 笔 · 成交 ${fmtNum(r.total)} 元 · 概算 ${fmtNum(r.budget_total)} 元`],
      ["峰值 6 月窗口", `${fmtDate(r.peak_window_start || r.window_start).slice(0, 10)} ~ ${fmtDate(r.peak_window_end || r.window_end).slice(0, 10)}（${fmtNum(r.peak_window_total ?? r.total)} 元 / ${r.peak_window_count ?? r.project_count} 笔）`],
    ],
  },
  indicators: {
    path: "indicators",
    filters: [
      { name: "indicator_code", label: "指标", options: ["", "SHOULD_TENDER_PROJECT_COUNT", "SHOULD_TENDER_AMOUNT_WAN", "FRAGMENTED_PROJECT_COUNT", "FRAGMENTED_AMOUNT_WAN", "FRAGMENTED_AMOUNT_RATIO"] },
      { name: "period_type", label: "期间类型", options: ["", "MONTH", "YEAR"] },
      { name: "period_key", label: "期间" },
      { name: "include_total", label: "含合计", options: ["true", "false"] },
    ],
    columns: [
      { key: "indicator_name", title: "指标" },
      { key: "period_type", title: "类型" },
      { key: "period_key", title: "期间" },
      { key: "unit_name", title: "单位" },
      { key: "indicator_value", title: "指标值", num: true, fmt: fmtNum },
      { key: "value_unit", title: "单位" },
      { key: "numerator", title: "分子(元)", num: true, fmt: fmtNum },
      { key: "denominator", title: "分母(元)", num: true, fmt: fmtNum },
    ],
  },
  quality: {
    path: "quality",
    paged: false,
    filters: [
      { name: "source_name", label: "数据源" },
      { name: "issue_type", label: "问题类别", options: ["", "数据异常", "规则排除", "数据补全", "规则提示"] },
    ],
    columns: [
      { key: "source_name", title: "数据源" },
      { key: "issue_type", title: "类别", render: (r) => el("span", { class: "badge", text: r.issue_type }) },
      { key: "reason", title: "问题", wrap: true },
      { key: "issue_count", title: "数量", num: true, fmt: fmtInt },
      { key: "detail", title: "说明", wrap: true },
      { key: "samples", title: "样例", wrap: true },
    ],
  },
  details: {
    path: "quality/details",
    filters: [
      { name: "source_name", label: "数据源" },
      { name: "issue_type", label: "问题类别", options: ["", "数据异常", "规则排除", "数据补全", "规则提示"] },
      { name: "reason", label: "问题" },
      { name: "keyword", label: "关键字" },
    ],
    columns: [
      { key: "source_name", title: "数据源" },
      { key: "row_number", title: "行号", num: true },
      { key: "project_id", title: "编号" },
      { key: "project_name", title: "项目名称", wrap: true },
      { key: "unit_name", title: "单位" },
      { key: "status", title: "状态" },
      { key: "issue_type", title: "类别" },
      { key: "reason", title: "问题", wrap: true },
      { key: "detail", title: "说明", wrap: true },
    ],
  },
  names: {
    path: "name-samples",
    filters: [
      { name: "category", label: "类别", options: ["", "货物", "服务", "工程"] },
      { name: "match_method", label: "匹配方式", options: ["", "exact", "prototype", "raw"] },
      { name: "canonical_name", label: "归一名称" },
      { name: "keyword", label: "关键字" },
    ],
    columns: [
      { key: "project_id", title: "编号" },
      { key: "unit_name", title: "单位" },
      { key: "period_key", title: "期间" },
      { key: "project_name", title: "项目名称", wrap: true },
      { key: "category", title: "类别" },
      { key: "extracted_name", title: "提取名称", wrap: true },
      { key: "canonical_name", title: "归一名称" },
      { key: "match_method", title: "匹配方式", render: (r) => el("span", { class: `badge ${METHOD_BADGE_MAP[r.match_method] || ""}`, text: r.match_method || "—" }) },
      { key: "match_score", title: "相似度", num: true, fmt: (v) => (v === null || v === undefined ? "" : fmtNum(v, 4)) },
    ],
  },
};

function renderTabFilters() {
  const cfg = TABS[state.tab];
  const box = clear($("#tab-filters"));
  const values = state.tabFilters[state.tab] || {};
  for (const f of cfg.filters) {
    let input;
    if (f.options) {
      input = el("select", { name: f.name }, f.options.map((o) => el("option", { value: o, text: o || "全部" })));
    } else {
      input = el("input", { name: f.name });
    }
    input.value = values[f.name] ?? (f.options ? f.options[0] : "");
    box.appendChild(el("div", { class: "field" }, [el("label", { text: f.label }), input]));
  }
  if (cfg.paged !== false) {
    const ps = el("select", { name: "__page_size" }, [10, 20, 50, 100, 200].map((n) => el("option", { value: n, text: `${n}/页` })));
    ps.value = String(state.pageSize);
    box.appendChild(el("div", { class: "field" }, [el("label", { text: "每页" }), ps]));
  }
  box.appendChild(el("button", { class: "btn primary", text: "查询", onclick: () => { collectTabFilters(); state.page = 1; loadTab(); } }));
  box.appendChild(el("button", { class: "btn", text: "重置", onclick: () => { state.tabFilters[state.tab] = {}; state.page = 1; renderTabFilters(); loadTab(); } }));
}

function collectTabFilters() {
  const values = {};
  for (const node of $$("#tab-filters [name]")) {
    if (node.name === "__page_size") state.pageSize = Number(node.value);
    else values[node.name] = node.value.trim();
  }
  state.tabFilters[state.tab] = values;
}

function renderGroupsAccordion(table, columns, rows) {
  clear(table);
  const thead = el("thead", null, el("tr", null, columns.map((c) => el("th", { class: c.num ? "num" : "", text: c.title }))));
  const tbody = el("tbody");
  if (!rows.length) {
    tbody.appendChild(el("tr", null, el("td", { class: "empty", colspan: columns.length, text: "暂无疑点分组数据" })));
  }

  const subCols = [
    { key: "project_id", title: "申请编号" },
    { key: "project_name", title: "零星采购项目名称", wrap: true },
    { key: "category", title: "类别" },
    { key: "supplier_name", title: "成交供应商", wrap: true },
    { key: "deal_amount", title: "成交金额(元)", num: true, fmt: fmtNum },
    { key: "budget_amount", title: "概算金额(元)", num: true, fmt: fmtNum },
    { key: "business_date", title: "通知日期", fmt: (v) => fmtDate(v).slice(0, 10) },
    { key: "matched_rules", title: "单笔规则" },
  ];

  rows.forEach((row, idx) => {
    const tr = el("tr", { class: "clickable" });
    for (const c of columns) {
      const raw = row[c.key];
      const td = el("td", { class: c.num ? "num" : c.wrap ? "wrap" : "" });
      if (c.render) {
        const content = c.render(row, idx);
        td.appendChild(content instanceof Node ? content : document.createTextNode(content ?? ""));
      } else {
        td.textContent = c.fmt ? c.fmt(raw) : Array.isArray(raw) ? raw.join("、") : raw ?? "";
      }
      tr.appendChild(td);
    }

    const expandTr = el("tr", { class: "group-expand-row hidden" });
    const expandTd = el("td", { colspan: columns.length });
    const projects = row.projects || [];
    const subWrap = el("div", { class: "sub-table-box" });
    const subTbl = el("table", { class: "sub-table" });
    renderTable(subTbl, subCols, projects, (proj) => {
      openDrawer(
        `组内零星采购 · ${proj.project_id}`,
        [
          ["所属分组", row.group_id || "—"],
          ["项目名称", proj.project_name],
          ["成交供应商", proj.supplier_name || "—"],
          ["金额（成交/概算）", `${fmtNum(proj.deal_amount)} / ${fmtNum(proj.budget_amount)} 元`],
          ["风险说明", proj.risk_description],
        ],
        proj
      );
    });
    subWrap.appendChild(subTbl);
    expandTd.appendChild(el("div", { style: "font-size:12px;color:var(--muted);padding:8px 0 6px" }, [
      `组内包含 ${projects.length} 笔零星采购（点击任意一行查看完整 JSON 证据）：`,
    ]));
    expandTd.appendChild(subWrap);
    expandTr.appendChild(expandTd);

    tr.addEventListener("click", () => {
      const opening = expandTr.classList.contains("hidden");
      expandTr.classList.toggle("hidden", !opening);
      tr.classList.toggle("expanded", opening);
    });
    tbody.append(tr, expandTr);
  });
  table.append(thead, tbody);
}

async function loadTab() {
  if (!state.resultKept) return;
  const cfg = TABS[state.tab];
  const { taskId, period, unit } = resultParams();
  const filters = state.tabFilters[state.tab] || {};
  const params = { ...filters };
  if (["alerts", "groups", "names"].includes(state.tab)) { params.period = period; params.unit = unit; }
  else if (["indicators", "details"].includes(state.tab) && unit && !params.unit) params.unit = unit;
  if (state.tab === "groups") params.include_projects = "true";
  if (cfg.paged !== false) { params.page = state.page; params.page_size = state.pageSize; }
  try {
    const { data } = await api("GET", `${API}/tasks/${encodeURIComponent(taskId)}/${cfg.path}${qs(params)}`);
    const rows = data.items || [];
    if (cfg.accordion) {
      renderGroupsAccordion($("#tab-table"), cfg.columns, rows);
    } else {
      const onRow = cfg.detailTitle ? (r) => openDrawer(cfg.detailTitle(r), cfg.detailPairs(r), r) : null;
      renderTable($("#tab-table"), cfg.columns, rows, onRow);
    }
    renderPager(data, cfg.paged !== false);
  } catch (_) {
    clear($("#tab-table")).appendChild(el("tr", null, el("td", { class: "empty", text: "请先运行分析任务或输入有效 task_id 加载结果" })));
    clear($("#tab-pager"));
  }
}

function renderPager(data, paged) {
  const box = clear($("#tab-pager"));
  if (!paged) { box.appendChild(el("span", { text: `共 ${fmtInt(data.total)} 条` })); return; }
  const prev = el("button", { class: "btn small", text: "上一页", disabled: data.page <= 1 || undefined,
    onclick: () => { state.page -= 1; loadTab(); } });
  const next = el("button", { class: "btn small", text: "下一页", disabled: data.page >= data.total_pages || undefined,
    onclick: () => { state.page += 1; loadTab(); } });
  const jump = el("input", { type: "number", min: 1, max: Math.max(1, data.total_pages), value: data.page, style: "width:70px;padding:4px 8px" });
  const go = el("button", { class: "btn small", text: "跳转", onclick: () => {
    state.page = Math.min(Math.max(1, Number(jump.value) || 1), Math.max(1, data.total_pages));
    loadTab();
  } });
  box.append(prev, el("span", { text: `第 ${data.page} / ${data.total_pages || 0} 页 · 共 ${fmtInt(data.total)} 条` }), next, jump, go);
}

function switchTab(name) {
  state.tab = name;
  state.page = 1;
  $$("#result-tabs .tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  renderTabFilters();
  loadTab();
}

function drillToAlerts(groupId) {
  state.tabFilters.alerts = { group_id: groupId, rule_code: "FRAGMENTED_PURCHASE" };
  switchTab("alerts");
}

function exportFile(kind) {
  const { taskId, period, unit } = resultParams();
  const params = { period, unit };
  if (kind === "jsonl") params.rule_code = (state.tabFilters.alerts || {}).rule_code;
  const url = `${API}/tasks/${encodeURIComponent(taskId)}/exports/${kind}${qs(params)}`;
  const a = el("a", { href: url, download: "" });
  document.body.appendChild(a);
  a.click();
  a.remove();
  addLog({ method: "GET", path: url, status: "下载", ms: 0, code: "-", body: "浏览器下载文件" });
}

async function showRawJsonDrawer() {
  const { taskId, period, unit } = resultParams();
  let payload = state.lastSummaryPayload;
  try {
    const { data } = await api("GET", `${API}/tasks/${encodeURIComponent(taskId)}/result${qs({ sections: "summary,quality", period, unit })}`);
    payload = data;
  } catch (_) { /* 兜底 */ }
  openDrawer(`原始 JSON · ${taskId}`, [["期间", period || "全部"], ["单位", unit || "全部"]], payload || {});
}

/* ---------------- 任务列表 ---------------- */
async function loadTasks() {
  try {
    const { data } = await api("GET", `${API}/tasks${qs({ status: $("#tasks-status").value, page: 1, page_size: 200 })}`);
    renderTable($("#tasks-table"), [
      { key: "task_id", title: "task_id", render: (r) => el("code", { text: r.task_id }) },
      { key: "status", title: "状态", render: (r) => el("span", { class: `badge ${r.status}`, text: r.status }) },
      { key: "progress", title: "进度", render: (r) => el("span", null, [
        el("span", { class: "mini-bar" }, el("div", { style: `width:${r.progress}%` })), `${r.progress}%`]) },
      { key: "stage_label", title: "阶段" },
      { key: "source_files", title: "数据源", wrap: true, render: (r) => `${r.source_files.project_ledger || "—"} / ${r.source_files.small_purchase || "—"}` },
      { key: "started_at", title: "开始", fmt: fmtDate },
      { key: "elapsed_ms", title: "耗时(ms)", num: true, fmt: fmtInt },
      { key: "callback_status", title: "回调" },
      { key: "ops", title: "操作", render: (r) => el("span", null, [
        el("button", { class: "btn small", text: "进度", onclick: () => { setTaskId(r.task_id); showView("upload"); renderProgress(r);
          if (r.status === "RUNNING" || r.status === "QUEUED") trackTask(r.task_id); } }),
        " ",
        el("button", { class: "btn small", text: "结果", disabled: r.status !== "SUCCESS" || undefined,
          onclick: () => { setTaskId(r.task_id); showView("results"); loadResults(); } }),
        " ",
        el("button", { class: "btn small danger", text: "释放", onclick: () => releaseTask(r.task_id) }),
      ]) },
    ], data.items);
  } catch (_) { /* toast 已提示 */ }
}

async function releaseTask(taskId) {
  if (!confirm(`确认释放任务 ${taskId} 的内存结果？（已上传的 Excel 槽位文件不会删除）`)) return;
  try {
    await api("DELETE", `${API}/tasks/${encodeURIComponent(taskId)}`);
    toast(`已释放 ${taskId}`, "ok");
    if (state.taskId === taskId) setTaskId(null);
    loadTasks();
    refreshHealth();
  } catch (_) { /* toast 已提示 */ }
}

/* ---------------- 规则配置 ---------------- */
async function loadConfig() {
  try {
    const { data } = await api("GET", `${API}/config`);
    const node = $("#config-view");
    const highlighted = renderJsonHighlight(data);
    highlighted.id = "config-view";
    highlighted.classList.add("scroll");
    node.replaceWith(highlighted);
  } catch (_) { /* toast 已提示 */ }
}

async function validateConfig() {
  let cfg;
  try { cfg = JSON.parse($("#config-input").value); } catch (e) { toast(`JSON 格式错误：${e.message}`, "err"); return; }
  const out = $("#config-result");
  try {
    const { data } = await api("POST", `${API}/config/validate`, { config: cfg });
    const highlighted = renderJsonHighlight(data);
    highlighted.id = "config-result";
    highlighted.classList.add("scroll");
    highlighted.style.marginTop = "12px";
    out.replaceWith(highlighted);
    toast("配置校验通过", "ok");
  } catch (e) {
    out.textContent = `校验失败：${e.message}`;
  }
}

/* ---------------- 请求历史 ---------------- */
function renderLogs() {
  renderTable($("#logs-table"), [
    { key: "time", title: "时间" },
    { key: "method", title: "方法", render: (r) => el("span", { class: `badge method-${r.method}`, text: r.method }) },
    { key: "path", title: "路径", wrap: true },
    { key: "status", title: "HTTP", render: (r) => el("span", {
      class: `badge ${r.status >= 200 && r.status < 300 ? "ok" : r.status === "下载" ? "info" : "err"}`, text: String(r.status) }) },
    { key: "code", title: "业务 code" },
    { key: "ms", title: "耗时(ms)", num: true },
    { key: "replay", title: "操作", render: (r) => el("button", {
      type: "button",
      class: "btn small",
      text: "在调试台重放",
      onclick: (e) => { e.stopPropagation(); window.RiskApiDebugger.replayFromLog(r); },
    }) },
  ], state.logs, (row) => {
    let parsed = row.body;
    try { parsed = JSON.parse(row.body); } catch (_) { /* 原样文本 */ }
    openDrawer(`请求详情 · ${row.method} ${row.path}`, [["HTTP 状态", String(row.status)], ["业务 code", String(row.code)], ["耗时", `${row.ms} ms`]], parsed);
  });
}

/* ---------------- 初始化与全局导出 ---------------- */
function init() {
  window.RiskApp = {
    el, clear, fmtNum, fmtInt, fmtDate, toast, copyText,
    renderJsonHighlight, addLog, showView, setTaskId, loadResults,
    getTaskId: () => state.taskId,
  };

  $$(".nav-btn").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
  $$("#result-tabs .tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
  $("#health").addEventListener("click", refreshHealth);
  $("#copy-task-chip").addEventListener("click", () => copyText(state.taskId || ""));
  $("#upload-form").addEventListener("submit", submitUpload);
  $("#refresh-slots").addEventListener("click", () => refreshSlots().catch(() => {}));
  $("#open-json-in-debugger").addEventListener("click", () => window.RiskApiDebugger.openEndpoint("create_json_task"));
  $("#res-load").addEventListener("click", loadResults);
  $("#res-export-excel").addEventListener("click", () => exportFile("excel"));
  $("#res-export-jsonl").addEventListener("click", () => exportFile("jsonl"));
  $("#res-raw").addEventListener("click", showRawJsonDrawer);
  $("#tasks-refresh").addEventListener("click", loadTasks);
  $("#tasks-status").addEventListener("change", loadTasks);
  $("#config-load").addEventListener("click", loadConfig);
  $("#config-validate").addEventListener("click", validateConfig);
  $("#logs-clear").addEventListener("click", () => { state.logs = []; renderLogs(); });
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#detail-drawer").addEventListener("click", (e) => { if (e.target.id === "detail-drawer") closeDrawer(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeDrawer();
      $("#code-modal").classList.add("hidden");
    }
  });

  bindDropzones();
  renderTabFilters();
  window.RiskApiDebugger.init();
  refreshHealth();
  setInterval(refreshHealth, 10000);
}

document.addEventListener("DOMContentLoaded", init);
