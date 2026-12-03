/* 交互式 API 调试台模块（三栏工作台 + SSE 流监控 + 代码生成 + 历史回放） */
"use strict";

(function () {
  const { ENDPOINTS, resolveUrl, generateCodeSnippets } = window.RiskApiCatalog;

  const dbg = {
    selectedId: ENDPOINTS[1].id, // 默认高亮 POST /api/v1/tasks/json 便于快速试用
    inputs: {},
    activeTab: "params",
    respTab: "pretty",
    lastResp: null,
    sseSource: null,
    sseEvents: [],
    codeLang: "curl",
    lastSnippets: null,
  };

  function host() { return window.RiskApp; }

  function currentEp() {
    return ENDPOINTS.find((e) => e.id === dbg.selectedId) || ENDPOINTS[0];
  }

  function ensureState(ep) {
    if (!dbg.inputs[ep.id]) {
      const init = { path: {}, query: {}, form: {}, files: {}, jsonBody: ep.sampleBody ? JSON.stringify(ep.sampleBody, null, 2) : "" };
      for (const p of ep.pathParams || []) init.path[p.name] = p.default || "";
      for (const q of ep.queryParams || []) init.query[q.name] = q.default ?? "";
      for (const f of ep.formFields || []) init.form[f.name] = f.default ?? "";
      dbg.inputs[ep.id] = init;
    }
    return dbg.inputs[ep.id];
  }

  /* ---------------- 左侧目录渲染 ---------------- */
  function renderCatalog(filterText = "") {
    const { el, clear } = host();
    const box = clear(document.querySelector("#dbg-catalog"));
    const kw = filterText.trim().toLowerCase();
    const groups = [];
    const byGroup = {};
    for (const ep of ENDPOINTS) {
      if (kw && !ep.title.toLowerCase().includes(kw) && !ep.path.toLowerCase().includes(kw) && !ep.method.toLowerCase().includes(kw)) {
        continue;
      }
      if (!byGroup[ep.group]) { byGroup[ep.group] = []; groups.push(ep.group); }
      byGroup[ep.group].push(ep);
    }
    for (const g of groups) {
      const wrap = el("div", { class: "catalog-group" }, [
        el("div", { class: "catalog-group-title" }, [el("span", { text: g }), el("span", { text: String(byGroup[g].length) })]),
      ]);
      for (const ep of byGroup[g]) {
        wrap.appendChild(el("button", {
          type: "button",
          class: `ep-item ${ep.id === dbg.selectedId ? "active" : ""}`,
          "data-ep-id": ep.id,
          onclick: () => selectEndpoint(ep.id),
        }, [
          el("span", { class: `badge method-${ep.method}`, text: ep.method }),
          el("div", { class: "ep-meta" }, [
            el("div", { class: "ep-title", text: ep.title }),
            el("div", { class: "ep-path", text: ep.path.replace("/api/v1", "") }),
          ]),
        ]));
      }
      box.appendChild(wrap);
    }
    if (!groups.length) box.appendChild(el("div", { class: "empty", text: "无匹配端点" }));
  }

  function selectEndpoint(id) {
    closeSse();
    dbg.selectedId = id;
    const ep = currentEp();
    dbg.activeTab = ep.mode === "json" && ep.method === "POST" ? "body" : ep.mode === "multipart" ? "body" : "params";
    renderCatalog(document.querySelector("#dbg-search").value);
    renderWorkbench();
  }

  /* ---------------- 右侧工作台 ---------------- */
  function renderWorkbench() {
    const { el, clear } = host();
    const ep = currentEp();
    const st = ensureState(ep);
    const wb = clear(document.querySelector("#dbg-workbench"));

    const resolvedUrl = resolveUrl(ep, st.path, st.query);
    const reqCard = el("div", { class: "card" }, [
      el("div", { style: "display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:10px" }, [
        el("div", null, [
          el("h3", { style: "margin:0" }, [ep.title, el("small", { text: ep.summary })]),
        ]),
      ]),
      el("div", { class: "url-bar" }, [
        el("span", { class: `badge method-${ep.method}`, text: ep.method }),
        el("span", { class: "url-text", id: "dbg-url-preview", text: resolvedUrl }),
        el("button", { type: "button", class: "btn small", text: "生成代码", onclick: openCodeModal }),
        el("button", {
          type: "button",
          class: "btn primary",
          id: "dbg-send",
          text: ep.mode === "sse" ? (dbg.sseSource ? "断开流" : "建立 SSE 连接") : "发送请求",
          onclick: () => (ep.mode === "sse" ? toggleSse() : sendRequest()),
        }),
      ]),
    ]);

    /* 快捷填值栏（若含 task_id 路径参数） */
    if ((ep.pathParams || []).some((p) => p.name === "task_id")) {
      const curTask = host().getTaskId();
      reqCard.appendChild(el("div", { class: "dbg-quick" }, [
        el("button", {
          type: "button",
          class: "btn small",
          disabled: !curTask || undefined,
          text: curTask ? `填入当前任务 (${curTask})` : "暂无当前任务",
          onclick: () => { st.path.task_id = curTask; renderWorkbench(); },
        }),
        el("button", {
          type: "button",
          class: "btn small",
          text: "填入 latest",
          onclick: () => { st.path.task_id = "latest"; renderWorkbench(); },
        }),
      ]));
    }

    /* 参数 / Body Tabs */
    const tabs = [];
    if ((ep.pathParams && ep.pathParams.length) || (ep.queryParams && ep.queryParams.length)) {
      tabs.push({ id: "params", label: "Path / Query 参数" });
    }
    if ((ep.method === "POST" && ep.sampleBody) || ep.mode === "multipart") {
      tabs.push({ id: "body", label: ep.mode === "multipart" ? "Form / 文件上传" : "JSON Body" });
    }
    if (!tabs.some((t) => t.id === dbg.activeTab)) {
      dbg.activeTab = tabs[0] ? tabs[0].id : "none";
    }

    if (tabs.length) {
      const tabBar = el("div", { class: "tabs" }, tabs.map((t) =>
        el("button", {
          type: "button",
          class: `tab ${dbg.activeTab === t.id ? "active" : ""}`,
          text: t.label,
          onclick: () => { dbg.activeTab = t.id; renderWorkbench(); },
        })
      ));
      reqCard.appendChild(tabBar);
      if (dbg.activeTab === "params") reqCard.appendChild(renderParamsPane(ep, st));
      if (dbg.activeTab === "body") reqCard.appendChild(renderBodyPane(ep, st));
    } else {
      reqCard.appendChild(el("div", { style: "color:var(--muted);font-size:12.5px", text: "该端点无需额外参数，点击右侧「发送请求」即可。" }));
    }

    wb.appendChild(reqCard);
    wb.appendChild(renderResponseCard(ep));
  }

  function updateUrlPreview(ep, st) {
    const node = document.querySelector("#dbg-url-preview");
    if (node) node.textContent = resolveUrl(ep, st.path, st.query);
  }

  function renderParamsPane(ep, st) {
    const { el } = host();
    const wrap = el("div", { class: "dbg-form-grid" });
    for (const p of ep.pathParams || []) {
      const inp = el("input", { value: st.path[p.name] || "", placeholder: p.placeholder || "" });
      inp.addEventListener("input", () => { st.path[p.name] = inp.value; updateUrlPreview(ep, st); });
      wrap.appendChild(el("div", { class: "field" }, [el("label", { text: `Path · {${p.name}}` }), inp]));
    }
    for (const q of ep.queryParams || []) {
      let inp;
      if (q.options) {
        inp = el("select", null, q.options.map((o) => el("option", { value: o, text: o || "（不传）" })));
        inp.value = st.query[q.name] ?? (q.default ?? "");
        inp.addEventListener("change", () => { st.query[q.name] = inp.value; updateUrlPreview(ep, st); });
      } else {
        inp = el("input", { value: st.query[q.name] ?? "", placeholder: q.placeholder || "" });
        inp.addEventListener("input", () => { st.query[q.name] = inp.value; updateUrlPreview(ep, st); });
      }
      wrap.appendChild(el("div", { class: "field" }, [el("label", { text: `Query · ${q.label}` }), inp]));
    }
    return wrap;
  }

  function renderBodyPane(ep, st) {
    const { el } = host();
    if (ep.mode === "multipart") {
      const box = el("div");
      const filesGrid = el("div", { class: "dbg-form-grid", style: "margin-bottom:12px" });
      for (const ff of ep.fileFields || []) {
        const inp = el("input", { type: "file", accept: ".xlsx" });
        const note = el("span", { style: "font-size:12px;color:var(--muted)", text: st.files[ff.name] ? `已选：${st.files[ff.name].name}` : "未选择文件" });
        inp.addEventListener("change", () => {
          st.files[ff.name] = inp.files[0] || null;
          note.textContent = st.files[ff.name] ? `已选：${st.files[ff.name].name}` : "未选择文件";
        });
        filesGrid.appendChild(el("div", { class: "field" }, [el("label", { text: `File · ${ff.label}` }), inp, note]));
      }
      box.appendChild(filesGrid);

      const formGrid = el("div", { class: "dbg-form-grid" });
      for (const f of ep.formFields || []) {
        let inp;
        if (f.options) {
          inp = el("select", null, f.options.map((o) => el("option", { value: o, text: o || "（不传）" })));
          inp.value = st.form[f.name] ?? (f.default ?? "");
          inp.addEventListener("change", () => { st.form[f.name] = inp.value; });
        } else {
          inp = el("input", { value: st.form[f.name] ?? "", placeholder: f.placeholder || "" });
          inp.addEventListener("input", () => { st.form[f.name] = inp.value; });
        }
        formGrid.appendChild(el("div", { class: "field" }, [el("label", { text: `Form · ${f.label}` }), inp]));
      }
      box.appendChild(formGrid);
      return box;
    }

    const box = el("div");
    const ta = el("textarea", { rows: 14, class: "mono" });
    ta.value = st.jsonBody;
    ta.addEventListener("input", () => { st.jsonBody = ta.value; });
    box.appendChild(el("div", { style: "display:flex;gap:8px;margin-bottom:8px" }, [
      el("button", {
        type: "button",
        class: "btn small",
        text: "格式化 JSON",
        onclick: () => {
          try { st.jsonBody = JSON.stringify(JSON.parse(ta.value), null, 2); ta.value = st.jsonBody; }
          catch (e) { host().toast(`JSON 格式有误：${e.message}`, "err"); }
        },
      }),
      el("button", {
        type: "button",
        class: "btn small",
        text: "恢复预置示例",
        onclick: () => { st.jsonBody = JSON.stringify(ep.sampleBody || {}, null, 2); ta.value = st.jsonBody; },
      }),
    ]));
    box.appendChild(ta);
    return box;
  }

  /* ---------------- 响应检视区 ---------------- */
  function renderResponseCard(ep) {
    const { el } = host();
    const card = el("div", { class: "card" });
    if (ep.mode === "sse") {
      card.appendChild(el("h3", null, ["SSE 实时事件流监控", el("small", { text: dbg.sseSource ? "连接中…" : "未连接" })]));
      const feed = el("div", { class: "sse-feed" });
      if (!dbg.sseEvents.length) feed.appendChild(el("div", { class: "empty", text: "点击上方「建立 SSE 连接」实时监听事件推送" }));
      for (const item of dbg.sseEvents) {
        feed.appendChild(el("div", { class: `sse-event ${item.type === "done" ? "done" : ""}` }, [
          el("div", { style: "display:flex;justify-content:space-between;margin-bottom:4px" }, [
            el("b", { text: `event: ${item.type}` }),
            el("span", { style: "color:var(--muted)", text: item.at }),
          ]),
          el("pre", { class: "mono", style: "margin:0;white-space:pre-wrap", text: JSON.stringify(item.payload, null, 2) }),
        ]));
      }
      card.appendChild(feed);
      return card;
    }

    const r = dbg.lastResp;
    if (!r) {
      card.appendChild(el("div", { class: "empty", text: "点击上方「发送请求」查看完整响应报文、业务 code、耗时与响应头" }));
      return card;
    }

    const ok = r.status >= 200 && r.status < 300 && (r.code === 0 || r.code === "-");
    const meta = el("div", { class: "resp-meta" }, [
      el("span", { class: `badge ${ok ? "ok" : "err"}`, text: `HTTP ${r.status}` }),
      el("span", { class: `badge ${r.code === 0 ? "ok" : r.code === "-" ? "" : "err"}`, text: `code: ${r.code}` }),
      el("span", { class: "badge info", text: `${r.ms} ms` }),
      el("span", { class: "badge", text: `${host().fmtInt(r.bytes)} B` }),
      el("span", { class: "spacer" }),
    ]);
    if (r.createdTaskId) {
      meta.appendChild(el("button", {
        type: "button",
        class: "btn small primary",
        text: "在结果驾驶舱查看",
        onclick: () => {
          host().setTaskId(r.createdTaskId, true);
          host().showView("results");
          host().loadResults();
        },
      }));
    }
    meta.appendChild(el("button", {
      type: "button",
      class: "btn small",
      text: "复制响应",
      onclick: () => host().copyText(r.rawText || ""),
    }));
    card.appendChild(meta);

    if (r.blobUrl) {
      card.appendChild(el("div", { style: "padding:14px;background:var(--surface-muted);border-radius:8px;display:flex;align-items:center;justify-content:space-between;gap:12px" }, [
        el("span", { text: `已接收二进制流文件：${r.filename}（${host().fmtInt(r.bytes)} 字节）` }),
        el("a", { class: "btn primary", href: r.blobUrl, download: r.filename, text: "保存文件" }),
      ]));
      return card;
    }

    card.appendChild(el("div", { class: "tabs" }, [
      { id: "pretty", label: "Pretty JSON（高亮）" },
      { id: "raw", label: "Raw 原文" },
      { id: "headers", label: "Response Headers" },
    ].map((t) => el("button", {
      type: "button",
      class: `tab ${dbg.respTab === t.id ? "active" : ""}`,
      text: t.label,
      onclick: () => { dbg.respTab = t.id; renderWorkbench(); },
    }))));

    if (dbg.respTab === "pretty") {
      if (r.parsed !== null) card.appendChild(host().renderJsonHighlight(r.parsed));
      else card.appendChild(el("pre", { class: "json-view", text: r.rawText }));
    } else if (dbg.respTab === "raw") {
      card.appendChild(el("pre", { class: "json-view", text: r.rawText }));
    } else {
      card.appendChild(host().renderJsonHighlight(r.headers));
    }
    return card;
  }

  /* ---------------- 发送与 SSE ---------------- */
  async function sendRequest() {
    const ep = currentEp();
    const st = ensureState(ep);
    const url = resolveUrl(ep, st.path, st.query);
    const opts = { method: ep.method, headers: {} };
    let replayBody;

    if (ep.mode === "multipart") {
      const fd = new FormData();
      for (const ff of ep.fileFields || []) {
        if (st.files[ff.name]) fd.append(ff.name, st.files[ff.name]);
      }
      for (const f of ep.formFields || []) {
        const v = st.form[f.name];
        if (v !== undefined && String(v).trim() !== "") fd.append(f.name, String(v).trim());
      }
      opts.body = fd;
    } else if (ep.method === "POST") {
      try {
        replayBody = JSON.parse(st.jsonBody || "{}");
      } catch (e) {
        host().toast(`JSON Body 语法错误：${e.message}`, "err");
        return;
      }
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(replayBody);
    }

    const sendBtn = document.querySelector("#dbg-send");
    if (sendBtn) { sendBtn.disabled = true; sendBtn.textContent = "请求中…"; }
    const started = performance.now();
    try {
      const resp = await fetch(url, opts);
      const ms = Math.round(performance.now() - started);
      const headersObj = {};
      resp.headers.forEach((v, k) => { headersObj[k] = v; });

      if (ep.mode === "binary" && resp.ok) {
        const blob = await resp.blob();
        const blobUrl = URL.createObjectURL(blob);
        dbg.lastResp = { status: resp.status, code: "-", ms, bytes: blob.size, headers: headersObj, blobUrl, filename: ep.filename || "download.bin", rawText: "" };
        host().addLog({ method: ep.method, path: url, status: resp.status, ms, code: "-", body: `Binary (${blob.size} B)`, epId: ep.id });
      } else {
        const rawText = await resp.text();
        let parsed = null;
        try { parsed = JSON.parse(rawText); } catch (_) { parsed = null; }
        const bizCode = parsed && typeof parsed.code === "number" ? parsed.code : "-";
        const createdTaskId = parsed?.data?.task_id && ep.method === "POST" ? parsed.data.task_id : null;
        if (createdTaskId) {
          const kept = ep.id === "create_excel_task"
            ? st.form.async_mode === "true" || st.form.keep_in_memory === "true"
            : !!replayBody?.async_mode || !!replayBody?.keep_in_memory;
          host().setTaskId(createdTaskId, kept);
        }
        dbg.lastResp = { status: resp.status, code: bizCode, ms, bytes: new Blob([rawText]).size, headers: headersObj, parsed, rawText, createdTaskId };
        host().addLog({ method: ep.method, path: url, status: resp.status, ms, code: bizCode, body: rawText.slice(0, 5120), epId: ep.id, jsonBody: replayBody });
      }
    } catch (err) {
      dbg.lastResp = { status: 0, code: "-", ms: Math.round(performance.now() - started), bytes: 0, headers: {}, parsed: null, rawText: String(err) };
      host().toast(`请求异常：${err}`, "err");
    } finally {
      renderWorkbench();
    }
  }

  function closeSse() {
    if (dbg.sseSource) { dbg.sseSource.close(); dbg.sseSource = null; }
  }

  function toggleSse() {
    if (dbg.sseSource) {
      closeSse();
      renderWorkbench();
      return;
    }
    const ep = currentEp();
    const st = ensureState(ep);
    const url = resolveUrl(ep, st.path, st.query);
    dbg.sseEvents = [];
    const es = new EventSource(url);
    dbg.sseSource = es;
    const push = (type, evt) => {
      let payload = evt.data;
      try { payload = JSON.parse(evt.data); } catch (_) { /* 保留文本 */ }
      dbg.sseEvents.unshift({ type, at: new Date().toLocaleTimeString(), payload });
      renderWorkbench();
    };
    es.addEventListener("progress", (e) => push("progress", e));
    es.addEventListener("done", (e) => { push("done", e); closeSse(); renderWorkbench(); });
    es.onerror = () => { closeSse(); host().toast("SSE 连接已关闭或出错", "err"); renderWorkbench(); };
    renderWorkbench();
  }

  /* ---------------- 多语言代码弹窗 ---------------- */
  function openCodeModal() {
    const ep = currentEp();
    const st = ensureState(ep);
    dbg.lastSnippets = generateCodeSnippets(ep, st);
    document.querySelector("#code-modal").classList.remove("hidden");
    renderCodeContent();
  }

  function renderCodeContent() {
    if (!dbg.lastSnippets) return;
    document.querySelectorAll("#code-tabs .tab").forEach((t) => t.classList.toggle("active", t.dataset.lang === dbg.codeLang));
    document.querySelector("#code-content").textContent = dbg.lastSnippets[dbg.codeLang] || "";
  }

  /* ---------------- 历史回放 ---------------- */
  function replayFromLog(entry) {
    const matched = entry.epId
      ? ENDPOINTS.find((e) => e.id === entry.epId)
      : ENDPOINTS.find((e) => e.method === entry.method && entry.path.split("?")[0].endsWith(e.path.replace(/\{task_id\}/g, "").split("{")[0]));
    const ep = matched || currentEp();
    dbg.selectedId = ep.id;
    const st = ensureState(ep);
    if (entry.jsonBody !== undefined) st.jsonBody = JSON.stringify(entry.jsonBody, null, 2);
    const qIdx = entry.path.indexOf("?");
    if (qIdx >= 0) {
      const sp = new URLSearchParams(entry.path.slice(qIdx + 1));
      for (const q of ep.queryParams || []) {
        if (sp.has(q.name)) st.query[q.name] = sp.get(q.name);
      }
    }
    host().showView("debugger");
    renderCatalog(document.querySelector("#dbg-search").value);
    renderWorkbench();
  }

  function initDebugger() {
    const search = document.querySelector("#dbg-search");
    if (search) search.addEventListener("input", () => renderCatalog(search.value));
    document.querySelectorAll("#code-tabs .tab").forEach((t) => {
      t.addEventListener("click", () => { dbg.codeLang = t.dataset.lang; renderCodeContent(); });
    });
    document.querySelector("#code-close").addEventListener("click", () => document.querySelector("#code-modal").classList.add("hidden"));
    document.querySelector("#code-modal").addEventListener("click", (e) => {
      if (e.target.id === "code-modal") e.target.classList.add("hidden");
    });
    document.querySelector("#code-copy").addEventListener("click", () => {
      host().copyText(document.querySelector("#code-content").textContent);
    });
    renderCatalog();
    renderWorkbench();
  }

  window.RiskApiDebugger = {
    init: initDebugger,
    openEndpoint: (id) => { selectEndpoint(id); host().showView("debugger"); },
    replayFromLog,
  };
})();
