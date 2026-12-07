# risk_inspection 风险巡查助手

采购风险巡查规则引擎，覆盖“应招未招”和“疑点零星采购”共 5 项指标。当前从 Excel 导出台账读取数据，输出 Excel 报告、JSONL 预警和 SQLite 预警库；后续可替换为业务数据库数据源与数据库写入端，作为定时任务的后端组件运行。

## 功能范围

| 指标 | 单位 | 说明 |
|---|---|---|
| 规避招标风险项目数 | 个 | 达到招标金额标准但采用非招标竞争方式的项目数 |
| 规避招标风险项目金额 | 万元 | 上述项目概算金额合计 |
| 疑点零星采购项目数 | 个 | 单笔超限（>5 万）或同单位同标的/同供应商近似名称 6 个月内成交累计 >5 万的项目数 |
| 疑点零星采购项目金额 | 万元 | 上述疑点项目概算金额合计 |
| 疑点零星采购项目总金额占比 | % | 疑点项目概算合计 / 同期全部有效采购项目（项目台账+零星采购）概算合计 |

规则口径来自 `规避招标风险规则-20261020.xlsx`。当前测试数据为 `零星采购台账(3)`；由于测试数据不含采购方式、中标公告时间等字段，“应招未招”使用 `data/sample/项目台账_样例.xlsx` 验证规则，真实台账到位后只需调整列映射。

## 快速开始

```bash
# 安装（推荐）
python -m pip install -e ".[dev]"

# 生成应招未招样例台账
python scripts/generate_sample_ledger.py

# 运行分析
python -m risk_inspection analyze \
  --project-ledger "data/sample/项目台账_样例.xlsx" \
  --small-purchase "零星采购台账(3)/零星采购台账/项目查询_零星采购2026-2023.xlsx" \
  --output-dir output
```

不安装也可直接运行：

```bash
PYTHONPATH=src python -m risk_inspection analyze ...
```

### 常用参数

| 参数 | 说明 |
|---|---|
| `--project-ledger` | 项目台账 xlsx（应招未招数据源，可省略） |
| `--small-purchase` | 零星采购明细 xlsx（疑点数据源，可省略，但不能两个都省略） |
| `--output-dir` | 输出目录，默认 `output` |
| `--excel` / `--jsonl` / `--sqlite` | 自定义三类输出路径 |
| `--no-sqlite` | 不写 SQLite 示例库 |
| `--period` | 只输出 `YYYY`（含年度及该年各月）或 `YYYY-MM` 期间的预警、指标、分组和名称样本 |
| `--unit` | 只输出指定单位（同步过滤预警、指标、疑点分组和名称样本） |
| `--config` | 指定规则配置，默认 `config/rules.json` |

## 输入数据

### 零星采购明细

默认读取 `项目查询_零星采购2026-2023.xlsx` 的 `项目查询` 工作表，表头在第 2 行。列映射见 `config/rules.json` 的 `columns.small_purchase`：

- 必选列：承办单位、项目名称、申请编号、项目类别、项目概算金额（元）、成交供应商名称、成交供应商统一社会信用代码、成交金额(元)、通知书发送时间、结果审批时间、项目状态
- 可选列（`optional_columns`）：`报价方式`、`成交下浮率（%）`、`物资名称`

### 项目台账

默认读取 `项目台账` 工作表，表头在第 1 行。列映射见 `columns.project_ledger`：

- 项目单位、项目名称、项目编号、项目类别、项目状态
- 采购方式
- 概算金额（元）、中标公告发布时间

列名或工作表名不一致时，修改 `config/rules.json` 即可，不需要改代码。读取时会自动匹配工作表名（忽略首尾空格）和列名（全角/半角括号与空白会归一）。

## 规则实现说明

### 应招未招

- 按 `项目编号`（空编号按 `单位|项目名称|日期`）去重，保留最新公告时间/最大概算金额的记录
- 项目状态：`中标公告`、`结果通知`、`项目资料归集`、`项目完成`
- 采购方式：`公开谈判`、`邀请谈判`、`公开询比`、`邀请询比`、`公开竞价`、`邀请竞价`
- 概算金额门槛：货物 ≥200 万、工程 ≥400 万、服务 ≥100 万（含等于）
- 直接采购、单一来源、公开招标等自然排除（并在数据质量中标注为 `规则排除`）
- 按 `中标公告发布时间` 归属月度/年度，按项目单位汇总（有有效发生额但 0 预警的单位/期间补齐 0 值行）

### 疑点零星采购

数据清洗：

- 默认开启 `date_fallback=true`：优先使用 `通知书发送时间`，为空时回退 `结果审批时间` 并标记为 `数据补全`
- 下浮点报价补全：当 `成交金额` 为空且存在合法 `成交下浮率（%）`（0~100）与 `概算金额` 时，按 `概算 × (1 - 下浮率 / 100)` 折算成交金额并标记为 `数据补全`
- 排除状态：`已终止`、`编制申请单`、`初始化`、`竞价汇总`、`发布公告`（标记为 `规则排除`）
- 排除测试名称（`测试`、`test`、纯数字等，大小写不敏感正则，标记为 `数据异常`）
- 重复申请编号（或空编号按 `单位|项目名称|日期`）保留最新/成交金额最大的一条

名称提取、语义向量与供应商归并：

- 当货物类记录存在非空且非泛化的 `物资名称` 可选列时，优先使用 `物资名称`；否则从 `项目名称` 中提取
- **第 1 层（结构去噪与精确归一）**：去掉单位、供电所、年份/年度、月份、批次、数量、“零星采购”“采购项目”“购置”等套话及工程/服务冒号地址/括号噪声；货物保留有意义的规格括号并清理前置“采购”和末尾“物资/单一来源”；周转房、员工宿舍、值班用房、房屋续租统一归并为 `房屋租赁`
- **第 2 层（向量标准标的原型匹配）**：对未命中精确词典的记录，默认使用本地离线模型 `BAAI/bge-small-zh-v1.5`（支持切换 `openai_api` / `tfidf` / `disabled`，结果持久化缓存于 `output/embedding_cache.db`）匹配标准标的原型库；货物原型库仅包含通用标品，避免科研/职创材料项目误聚
- **第 3 层（组内向量层次聚类）**：货物（R1，默认开启）、工程/服务长尾标的（R2）与同供应商拆单（R3，阈值 `0.60` + 业务词增强）均采用全连接（`complete`）层次聚类并执行运营商实体隔离与泛化批次防护，杜绝并查集或平均连接链式误聚
- R3 供应商归并优先按统一社会信用代码；若同一供应商名称在全量原始记录中仅对应唯一非空信用代码，则自动回填缺失代码的记录

四条疑点子规则：

0. `R0`：单笔成交金额 > 5 万（单笔超限）
1. `R1`：同承办单位 + 货物 + 同一标的（6 个月窗口 ≥2 笔且成交合计 > 5 万）
2. `R2`：同承办单位 + 工程/服务 + 同一标的（6 个月窗口 ≥2 笔且成交合计 > 5 万）
3. `R3`：同承办单位 + 同成交供应商 + 名称相似（6 个月窗口 ≥2 笔且成交合计 > 5 万）

6 个月窗口：

- 组内按时间排序，对每条记录取 `[t, t+6 个自然月)` 窗口
- 同一项目在多个规则/窗口命中只计一次，`matched_rules` 记录全部命中规则，证据取合计最大的窗口

指标：

- 疑点项目数：去重后的项目数
- 疑点项目金额：命中项目概算金额合计（万元，统一采用四舍五入）
- 占比：命中项目概算合计 / 同期同单位全部有效采购项目（有效已公告项目台账 + 有效零星采购）概算合计 × 100%（未提供项目台账时降级为仅零星采购概算合计并记录 `规则提示`）
- 有采购发生额但 0 预警的单位/期间也会补齐 0 值指标行

## 输出

运行后在 `output` 目录生成：

### `风险巡查结果.xlsx`

- `指标汇总`：5 项指标，按月/年、单位/合计
- `应招未招明细`：命中项目及风险描述
- `疑点明细`：命中项目、所属分组编号（`GRP-XXXX`）、标的名称、命中规则、窗口、关联项目数
- `疑点分组`：按项目关联图将共享零星采购的重叠窗口与跨 R0/R1/R2/R3 命中合并为互不重叠的「疑点零星采购组」（唯一 `分组编号`、整组去重项目数/成交与概算合计、涉及供应商与类别、峰值 6 个月窗口证据；带 `--period` 时补充 `本期项目数`、`本期成交金额（元）`）
- `名称提取`：全部有效记录的单位、期间、提取名称、归一名称、匹配方式和相似度，便于人工核对和补充同义词
- `数据质量`：按 `数据异常`、`规则排除`、`数据补全`、`规则提示` 分类汇总原因、数量和样例
- `数据质量明细`：逐行记录被排除、补全、去重或金额量级异常的台账行号、编号、单位、状态与具体说明
- `运行信息`：run_id、数据源、行数、预警数、配置快照

### `alerts.jsonl`

一条预警一行，字段与 `RiskAlert` 模型一致，便于对接其他系统或落库。

### `risk.db`（SQLite 示例）

- `risk_run`：每次运行的信息和配置快照（异常中断时也会记录 `FAILED` 状态与错误信息）
- `risk_alert`：项目级预警，`alert_key` 跨运行稳定，`(run_id, alert_key)` 唯一
- `risk_indicator`：指标快照
- `risk_data_quality`：数据质量统计（含 `issue_type` 分类，支持针对 `risk_data_quality`/`risk_alert`/`risk_run` 已知旧列自动 `ALTER TABLE` 补列）
- `risk_data_quality_detail`：数据质量行级明细（含 Excel 行号、编号、单位、状态与说明）

每次运行生成新的 `run_id`，保留历史快照，不覆盖旧结果。表结构见 `schema/sqlite.sql`。

## 配置

`config/rules.json` 为仓库默认模板配置（与包内默认副本 `src/risk_inspection/default_config.json` 保持同步）；现场需要定制阈值或词典时，建议复制一份并通过 `--config custom.json` 指定，避免覆盖默认模板影响单测校验：

- `should_tender.statuses/methods/thresholds/exclude_methods`
- `fragmented_purchase.window_months/threshold/similarity_threshold/min_deal_amount/exclude_statuses/test_name_patterns/date_fallback/date_fallback_column`
- `naming.boilerplate_prefixes/boilerplate_suffixes/keywords/synonyms`
- `semantic.provider/model/api_base/cache_path/enable_r1_clustering/enable_r2_clustering/enable_r3_semantic/prototypes`
- `columns.project_ledger` / `columns.small_purchase`（含 `optional_columns`）

修改后重新运行即可，不需要改代码。名称提取不理想时，优先补充 `naming.synonyms` 或 `naming.keywords`。

## 接入数据库

规则引擎只依赖两个协议：

- `risk_inspection.sources.base.DataSource`：`load_project_ledger()`、`load_small_purchases()`
- `risk_inspection.sinks.base.AlertSink`：`write(result)`

当前实现：

- `ExcelDataSource`：读取 xlsx
- `ExcelReportSink`、`JsonlAlertSink`、`SqliteAlertSink`：三种输出

接入业务数据库时：

1. 新建 `SqlDataSource`，执行查询并返回 `ProjectRecord` / `SmallPurchaseRecord`
2. 新建 `SqlAlertSink`，按 `schema/sqlite.sql` 的字段映射写入预警表
3. 调度器定时调用 `run_analysis(config, source, sink)` 即可

金额字段在 MySQL/PostgreSQL/Oracle 建议使用 `DECIMAL(18,2)` / `NUMBER(18,2)`，时间字段使用对应数据库的 `TIMESTAMP`。

## HTTP API 计算组件模式

本项目作为**无业务数据库**的计算组件挂载到业务后端：任务进度与结果仅保存在进程内存中（TTL 默认 1800 秒），不写入 `risk.db`；但上传的 Excel 槽位、`metadata.json`（原始文件名）与向量缓存 `embedding_cache.db`（文本原文）会持久化到 `output/`，容器部署时位于宿主机 bind mount，需要按数据安全要求清理。组件支持上传 Excel 触发分析、实时获取阶段进度（轮询 / SSE / Webhook）并直接返回结构化结果或流式 Excel 报告；同时内置了纯原生 HTML/CSS/JS 前端测试控制台。

```bash
# 安装 API 依赖
python -m pip install -e ".[api]"

# 启动 HTTP 服务（控制台：http://127.0.0.1:8000/ ；Swagger：http://127.0.0.1:8000/docs）
python -m risk_inspection serve --host 0.0.0.0 --port 8000 --upload-dir output/uploads
```

### `serve` 启动参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | HTTP 监听地址 |
| `--port` | `8000` | HTTP 监听端口 |
| `--config` | `None` | 规则配置文件路径（不传则同 `analyze` 自动发现） |
| `--upload-dir` | `output/uploads` | 上传 Excel 固定槽位目录 |
| `--ttl` | `1800` | 异步任务结果在内存中保留的秒数 |
| `--max-workers` | `2` | 后台计算线程池大小 |
| `--max-cached-tasks` | `20` | 内存中最多保留的终态任务数 |
| `--reload` | `False` | 开发模式热重载（仅使用默认参数） |

### 内置前端测试控制台与 API 调试台

- 访问 `http://127.0.0.1:8000/`（自动 `307` 重定向至 `/ui/`）即可使用，无需前端构建、无外部 CDN 依赖，内网离线可用。
- 左侧导航分为**业务巡查**与**研发调试**两组共 6 个页面：
  - **上传分析**：双列拖拽 `.xlsx` 上传区、固定槽位状态提示、折叠高级选项、8 阶段进度步进器（SSE 实时推送 + 轮询自动降级）。
  - **结果驾驶舱**：主次 KPI 卡片、SVG 疑点占比环图、R0–R3 分布条形图、Top 单位排名、6 张可筛选分页表格（分组下钻 + 右侧滑出详情抽屉）及 Excel/JSONL 导出。
  - **任务列表** / **规则配置**：内存任务管理与释放、生效配置只读查看与片段校验。
  - **API 调试台**：内置全部 19 个 `/api/v1` 端点目录与搜索（含预置 `POST /tasks/json` 示例）、可视化填参、SSE 流式监控、高亮 JSON 检视与一键生成 `curl` / Python (`httpx`) / Java (`RestTemplate`) 代码。
  - **请求历史**：保留最近 50 条接口调用，点击可抽屉查看响应详情并支持一键回填到 API 调试台重放。

### 上传临时文件管理策略

- 组件在 `--upload-dir` 仅维护两份固定槽位文件：`project_ledger.xlsx` 与 `small_purchase.xlsx`（外加 `metadata.json`）。
- 仅在用户上传对应类型的 Excel 时通过临时文件原子替换（`os.replace`）更新槽位；分析完成后或调用 `DELETE /api/v1/tasks/{task_id}` 释放内存结果时均**保留已上传文件**，且可通过 `reuse_existing=true` 在只重传单表时复用另一张已上传台账。
- 分析结果**不落库到 `risk.db`**，由调用方（主业务后端）拉取或通过 Webhook 接收后自行入库。
- `--ttl` 只控制内存中的任务结果，**不会删除** `output/uploads/`、`metadata.json` 或 `output/embedding_cache.db`；容器部署时这些文件位于宿主机 bind mount，需要按数据安全要求定期清理（见“容器化部署 → 数据保留与清理”）。

### 核心架构与约定

| 项目 | 约定 |
|---|---|
| **服务框架** | FastAPI + Uvicorn（接口前缀 `/api/v1`） |
| **文档与控制台** | Swagger UI：`/docs`；OpenAPI：`/openapi.json`；内置控制台：`/ui/`（`/` 307 重定向） |
| **鉴权与跨域** | **无鉴权**（面向可信内网后端直连）；已启用 `CORSMiddleware` |
| **内存托管策略** | **不读写 `risk.db`**；结果暂存于进程内存并按 TTL 自动回收（默认 `1800s`，最多保留 `20` 个终态任务），由主业务后端拉取后自行持久化，也可调用 `DELETE` 立即释放 |
| **`task_id` 别名** | 所有路径中的 `{task_id}` 均支持传入 `latest`，自动解析为内存中最近创建的任务 |

#### 统一响应信封与分页结构

除文件导出（`exports/excel`、`exports/jsonl`）与 SSE 事件流（`events`）外，全部接口返回统一信封与分页结构：

```json
// 统一响应信封
{ "code": 0, "message": "ok", "data": {} }

// 分页结构（data 内）
{ "items": [], "total": 1941, "page": 1, "page_size": 20, "total_pages": 98 }
```

#### 业务错误码

| `code` | HTTP 状态码 | 含义 | 常见触发场景 |
| :---: | :---: | :--- | :--- |
| `0` | `200` / `202` | 成功 | 同步计算返回 `200`，异步提交返回 `202` |
| `40001` | `400` | 请求参数校验失败 | 未传有效数据源、`period` 格式非法、无效枚举（`sort_by`/`sections`）、`callback_url` 非 `http(s)://` |
| `40002` | `400` | 文件或配置校验失败 | 上传非 `.xlsx` 文件、文件内容为空或损坏、缺失必填表头、`config_override` 非法 |
| `40401` | `404` | 资源不存在或已过期 | `task_id` 不存在、超过 TTL 已回收、已被 `DELETE` 释放、或 `latest` 无可用任务 |
| `40901` | `409` | 任务状态冲突 | 任务仍在 `QUEUED`/`RUNNING` 时请求 `/result`、`/exports/*` 或 `DELETE`（`data` 附当前进度） |
| `50000` | `500` | 服务端内部异常 | 规则执行或未预期系统错误 |

### 实时进度模型与 3 种追踪方式

#### 8 阶段进度模型

| `stage` | `progress` | `stage_label` | 典型附带 `metrics` |
| :--- | :---: | :--- | :--- |
| `QUEUED` | `0` | 任务已入队，等待执行 | — |
| `LOADING_EXCEL` | `5 → 15 → 25` | 读取台账数据 | `project_ledger_rows`、`small_purchase_rows` |
| `CLEANING` | `35` | 数据清洗与去重 | `valid_ledger_rows`、`valid_ledger_deduped`、`valid_small_rows` |
| `SHOULD_TENDER` | `45` | 应招未招规则检测 | `should_tender_alerts` |
| `SEMANTIC_NAMING` | `50 → 72` | 标的名称提取与语义向量归一 | `small_records`、`semantic_category`、`semantic_batch` |
| `FRAGMENTED_RULE` | `78 → 85` | 疑点零星采购滑窗与聚类 | `r012_matches`、`fragmented_alerts`、`group_count` |
| `AGGREGATING` | `95` | 月度/年度核心指标聚合 | `indicator_count`、`name_sample_count` |
| `SUCCESS` / `FAILED` | `100` / 停在失败阶段 | 分析完成 / 分析失败 | 完整核心计数字段 + `elapsed_ms` |

1. **轮询（`GET /api/v1/tasks/{task_id}/progress`）**：返回 `task_id`、`status`、`progress`、`stage`、`stage_label`、`message`、`metrics`、`stage_history`、`source_files`、`period`、`unit`、`callback_status`、`started_at`、`updated_at`、`finished_at`、`elapsed_ms`、`error_message`。
2. **SSE 实时推送（`GET /api/v1/tasks/{task_id}/events`）**：`Content-Type: text/event-stream`（已设置 `Cache-Control: no-cache`、`X-Accel-Buffering: no`）。阶段变更推送 `event: progress`；终态推送 `event: done` 后关闭；每 15 秒无变化发送 `: keep-alive`（若用 Nginx 反代建议关闭 `proxy_buffering`）。
3. **Webhook 回调（`callback_url`）**：终态时后台自动 `POST callback_url`，失败（非 2xx 或网络异常）重试 2 次（共 3 次，间隔 `0.5s`/`1.5s`，每次超时 `10s`），进度对象 `callback_status` 依次为 `PENDING` → `DELIVERED`/`FAILED`。回调 JSON 含 `task_id`、`status`、`progress`、`stage`、`message`、`error_message`、`result_url`、`excel_url`、`summary`；若开启 `callback_include_result=true` 且成功则额外附带 `result`。

### 接口详单（共 19 个端点，前缀 `/api/v1`）

#### 1. 任务触发与生命周期（6 个）

| 方法与路径 | 说明 | 核心参数 |
|---|---|---|
| `POST /api/v1/tasks` | 上传 Excel 触发分析（`multipart/form-data`） | 文件：`project_ledger` / `small_purchase`（`.xlsx`，至少一个或开启复用）；表单：`reuse_existing` (`false`)、`async_mode` (`true`)、`keep_in_memory` (`false`)、`period`、`unit`、`use_semantic`、`config_override`（JSON 串）、`callback_url`、`callback_include_result` (`false`)、`sections`（同步裁剪） |
| `POST /api/v1/tasks/json` | 推送 JSON 台账数组触发分析（`application/json`） | `project_ledger[]`、`small_purchase[]`（支持英文模型字段或配置中文表头名）；`async_mode`（**默认 `false`**）、其余字段同上（`config_override` 为对象） |
| `GET /api/v1/tasks` | 分页查看内存中的任务列表 | Query：`status`（`QUEUED`/`RUNNING`/`SUCCESS`/`FAILED`）、`page` (`1`)、`page_size` (`20`，上限 `200`) |
| `GET /api/v1/tasks/{task_id}/progress` | 轮询单任务进度（支持 `latest`） | 返回单任务实时进度与 `stage_history` |
| `GET /api/v1/tasks/{task_id}/events` | SSE 实时进度事件流（支持 `latest`） | 终态推送 `done` 并自动关闭连接 |
| `DELETE /api/v1/tasks/{task_id}` | 释放内存中缓存的任务结果 | 运行中返回 `40901`；不删除已保存的上传槽位文件 |

#### 2. 结构化结果拉取（7 个，均支持 `task_id=latest`）

| 方法与路径 | 说明 | Query 参数与返回说明 |
|---|---|---|
| `GET /api/v1/tasks/{task_id}/result` | 一次性拉取主结果 | `sections`（逗号分隔 `summary,indicators,alerts,groups,quality,quality_details,name_samples` 或 `all`，默认不含后两项大数组）、`period`、`unit`。`summary` 含 `kpis`、`by_rule`、`by_sub_rule`（`R0~R3`）、`top_units` |
| `GET /api/v1/tasks/{task_id}/indicators` | 分页拉取 5 项核心指标 | `indicator_code`、`period_type`（`MONTH`/`YEAR`）、`period_key`、`unit`、`include_total` (`true`)、`page` (`1`)、`page_size` (`50`，上限 `500`) |
| `GET /api/v1/tasks/{task_id}/alerts` | 分页拉取预警明细 | `rule_code`、`sub_rule`、`unit`、`period`、`category`、`group_id`、`group_key`、`supplier`（模糊）、`keyword`、`sort_by`（`business_date`/`deal_amount`/`budget_amount`/`window_total`）、`sort_order`（`desc`/`asc`）、`page` (`1`)、`page_size` (`20`，上限 `200`) |
| `GET /api/v1/tasks/{task_id}/groups` | 分页拉取疑点零星采购分组 | `unit`、`category`（`货物`/`服务`/`工程`）、`rule`（`R0~R3`）、`match_method`、`min_total`、`period`、`keyword`、`include_projects` (`false`，内嵌组内零星采购明细)、`sort_by`（`total`/`peak_window_total`/`project_count`/`window_start`）、`sort_order`、`page` (`1`)、`page_size` (`20`，上限 `200`) |
| `GET /api/v1/tasks/{task_id}/quality` | 获取数据质量汇总 | `source_name`、`issue_type`、`include_details` (`false`，为 `true` 时附带 `details`) |
| `GET /api/v1/tasks/{task_id}/quality/details` | 分页拉取行级质量明细 | `source_name`、`issue_type`、`reason`、`unit`、`keyword`、`page` (`1`)、`page_size` (`50`，上限 `500`) |
| `GET /api/v1/tasks/{task_id}/name-samples` | 分页拉取名称提取审计 | `unit`、`period`、`category`、`match_method`（`exact`/`prototype`/`raw`）、`canonical_name`、`keyword`、`page` (`1`)、`page_size` (`50`，上限 `500`) |

#### 3. 报告导出与系统运维（6 个）

| 方法与路径 | 说明 | 参数说明 |
|---|---|---|
| `GET /api/v1/tasks/{task_id}/exports/excel` | 从内存 `BytesIO` 实时下载 8-Sheet `.xlsx` | Query：`period`、`unit`（动态过滤并组装工作簿） |
| `GET /api/v1/tasks/{task_id}/exports/jsonl` | 流式下载 `alerts_{task_id}.jsonl` | Query：`period`、`unit`、`rule_code` |
| `GET /api/v1/health` | 组件探活与状态查看 | 返回 `active_tasks`、`cached_tasks`、`ttl_seconds`、`upload_dir`、`uploads`、`semantic_provider`、`semantic_model` |
| `GET /api/v1/uploads` | 查看上传槽位文件元信息 | 返回两槽位存在状态、原文件名、字节数与更新时间 |
| `GET /api/v1/config` | 获取当前服务端生效的默认规则配置 | 返回完整规则配置 JSON（敏感键自动脱敏） |
| `POST /api/v1/config/validate` | 校验规则配置片段（不落盘） | Body：`{"config": {...}}`，与默认配置深度合并后校验并返回 `{valid, errors, merged_config}` |

### 上游后端对接示例

#### curl（异步上传 / 进度 / SSE / 结果 / 下载 / 释放 / 复用单表）

```bash
# 1) 异步上传双表触发分析
curl -s -X POST "http://127.0.0.1:8000/api/v1/tasks" \
  -F "project_ledger=@data/sample/项目台账_样例.xlsx" \
  -F "small_purchase=@零星采购台账(3)/零星采购台账/项目查询_零星采购2026-2023.xlsx" \
  -F "async_mode=true" -F "use_semantic=true"

# 2) 轮询进度 或 订阅 SSE 实时进度流
curl -s "http://127.0.0.1:8000/api/v1/tasks/<TASK_ID>/progress"
curl -N "http://127.0.0.1:8000/api/v1/tasks/<TASK_ID>/events"

# 3) 拉取全量结构化结果 / 下载 Excel / 释放内存
curl -s "http://127.0.0.1:8000/api/v1/tasks/<TASK_ID>/result?sections=all" -o result.json
curl -f -L "http://127.0.0.1:8000/api/v1/tasks/<TASK_ID>/exports/excel" -o "风险巡查结果.xlsx"
curl -s -X DELETE "http://127.0.0.1:8000/api/v1/tasks/<TASK_ID>"

# 4) 仅重传零星采购并复用服务端已保存的项目台账槽位
curl -s -X POST "http://127.0.0.1:8000/api/v1/tasks" \
  -F "small_purchase=@项目查询_最新.xlsx" \
  -F "reuse_existing=true" -F "async_mode=true"
```

#### Python（`httpx`）

```python
import time
from pathlib import Path
import httpx

BASE_URL = "http://127.0.0.1:8000/api/v1"


def run_risk_inspection(ledger_file: Path, small_file: Path, save_excel: Path) -> dict:
    with httpx.Client(timeout=60.0) as client:
        with ledger_file.open("rb") as f1, small_file.open("rb") as f2:
            resp = client.post(
                f"{BASE_URL}/tasks",
                files={
                    "project_ledger": (ledger_file.name, f1, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                    "small_purchase": (small_file.name, f2, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                },
                data={"async_mode": "true", "use_semantic": "true"},
            )
        resp.raise_for_status()
        task_id = resp.json()["data"]["task_id"]

        while True:
            prog = client.get(f"{BASE_URL}/tasks/{task_id}/progress").json()["data"]
            if prog["status"] == "SUCCESS":
                break
            if prog["status"] == "FAILED":
                raise RuntimeError(f"巡查分析失败: {prog['error_message']}")
            time.sleep(0.5)

        result = client.get(f"{BASE_URL}/tasks/{task_id}/result", params={"sections": "all"}).json()["data"]
        save_excel.write_bytes(client.get(f"{BASE_URL}/tasks/{task_id}/exports/excel").content)
        client.delete(f"{BASE_URL}/tasks/{task_id}").raise_for_status()
        return result
```

#### Java（Spring Boot `RestTemplate`）

```java
import java.io.File;
import java.util.Map;
import org.springframework.core.io.FileSystemResource;
import org.springframework.http.*;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestTemplate;

public class RiskInspectionClient {

    private static final String BASE_URL = "http://127.0.0.1:8000/api/v1";
    private final RestTemplate restTemplate = new RestTemplate();

    @SuppressWarnings("unchecked")
    public Map<String, Object> analyzeAndFetchResult(File projectLedger, File smallPurchase)
            throws InterruptedException {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.MULTIPART_FORM_DATA);

        MultiValueMap<String, Object> body = new LinkedMultiValueMap<>();
        body.add("project_ledger", new FileSystemResource(projectLedger));
        body.add("small_purchase", new FileSystemResource(smallPurchase));
        body.add("async_mode", "true");
        body.add("use_semantic", "true");

        ResponseEntity<Map> submitResp = restTemplate.postForEntity(
                BASE_URL + "/tasks", new HttpEntity<>(body, headers), Map.class);
        String taskId = String.valueOf(((Map<String, Object>) submitResp.getBody().get("data")).get("task_id"));

        while (true) {
            Map<String, Object> progBody = restTemplate.getForObject(
                    BASE_URL + "/tasks/{id}/progress", Map.class, taskId);
            Map<String, Object> prog = (Map<String, Object>) progBody.get("data");
            String status = String.valueOf(prog.get("status"));
            if ("SUCCESS".equals(status)) break;
            if ("FAILED".equals(status)) {
                throw new IllegalStateException("Risk analysis failed: " + prog.get("error_message"));
            }
            Thread.sleep(500L);
        }

        try {
            Map<String, Object> resultBody = restTemplate.getForObject(
                    BASE_URL + "/tasks/{id}/result?sections=all", Map.class, taskId);
            return (Map<String, Object>) resultBody.get("data");
        } finally {
            restTemplate.delete(BASE_URL + "/tasks/{id}", taskId);
        }
    }
}
```

## 容器化部署（Docker Compose）

镜像只包含 Python 3.11 运行时与 `pyproject.toml` 中的第三方依赖，**不含业务代码与向量模型**；代码、规则、输出与模型均在运行时挂载。配套文件：`Dockerfile`、`.dockerignore`、`docker-compose.yml`、`.env.example`。

### 零初始化启动（目标机）

`docker-compose.yml` 内置了一次性 `init-permissions` 容器（与业务镜像相同，以 root 运行），启动时自动完成：

- 创建 `output/uploads/`；
- 仅对 `output/`、`output/uploads/`、`models_cache/` 顶层目录及 `output/` 顶层普通文件执行**非递归** `chown`，不会递归修改宿主机目录树；
- 校验 `OUTPUT_DIR` 最后一级目录名为 `output`、`MODELS_DIR` 最后一级目录名为 `models_cache`，拒绝 `/`、`/opt`、`/home` 等父目录。

因此以下 4 条手工初始化命令**全部不再需要**：

```bash
# 以下命令已由 init-permissions 容器自动完成，无需执行
mkdir -p ./output/uploads
cp .env.example .env
sed -i "s/^APP_UID=.*/APP_UID=$(id -u)/" .env
sed -i "s/^APP_GID=.*/APP_GID=$(id -g)/" .env
```

应用自身也会在上传时自动创建 `output/uploads/`（见 `api/uploads.py`），`output/` 下的 SQLite/JSONL/Excel 与向量缓存同样会自动建父目录；初始化容器只负责解决**顶层目录属主**问题，不再递归 `chown`。

```bash
# 目标机只需这一条（.env 可选，所有变量都有默认值）
docker compose up -d

# 宿主机部署用户 UID/GID 不是 1000 时，用一行前缀覆盖，无需改文件
APP_UID=$(id -u) APP_GID=$(id -g) docker compose up -d

docker compose ps
docker compose logs init-permissions   # 应输出 [init] ... 顶层属主已设为 ...
curl -s http://127.0.0.1:8000/api/v1/health
```

> 仅当需要修改端口、镜像标签、挂载路径等默认值时才执行 `cp .env.example .env` 并按需编辑；`APP_UID` / `APP_GID` 也已无需 `sed`。`OUTPUT_DIR` / `MODELS_DIR` 必须是专用目录（最后一级分别为 `output` / `models_cache`），不要填 `/`、`/opt`、`/home` 这类父目录。

### 在全新目录部署（含同机多套）

```bash
# 1. 新建干净部署目录（属主设为当前用户，避免 sudo 后目录归 root）
sudo mkdir -p /opt/risk_inspection
sudo chown "$(id -u):$(id -g)" /opt/risk_inspection

# 2. 解包交付物并导入镜像
scp risk_inspection_deploy.tar.gz user@目标主机:/tmp/     # 在构建机上执行
tar -xzf /tmp/risk_inspection_deploy.tar.gz -C /opt/risk_inspection
cd /opt/risk_inspection
gunzip -c risk-inspection-env_0.1.0_amd64.tar.gz | docker load

# 3. 启动（output/、output/uploads/ 由 init 容器自动创建，无需 mkdir）
docker compose up -d
docker compose ps
curl -s http://127.0.0.1:8000/api/v1/health
```

同一主机再部署一套时，换新目录、新端口、新容器名即可（镜像共用）：

```bash
mkdir -p /opt/risk_inspection2
tar -xzf /tmp/risk_inspection_deploy.tar.gz -C /opt/risk_inspection2
cd /opt/risk_inspection2
printf 'HOST_PORT=8001\nCONTAINER_NAME=risk-inspection-2\n' > .env
docker compose up -d
docker compose ps
```

> 部署目录解包后应包含：`docker-compose.yml`、`.env.example`、`src/`、`config/`、`models_cache/`、`risk-inspection-env_0.1.0_amd64.tar.gz`；`output/` 不需要预先创建。

### 构建机：构建、预下载模型与打包（有网环境）

```bash
# 1. 构建 linux/amd64 纯净依赖镜像（末尾的 . 是构建上下文）
docker buildx build --platform linux/amd64 --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple -t risk-inspection-env:0.1.0 --load .
docker image inspect risk-inspection-env:0.1.0 --format '{{.Os}}/{{.Architecture}}'   # 预期 linux/amd64

# 2. 用刚构建的镜像预下载离线向量模型到 ./models_cache
mkdir -p ./models_cache
docker run --rm --user "$(id -u):$(id -g)" -e HF_ENDPOINT=https://hf-mirror.com -v "$(pwd)/models_cache:/models" risk-inspection-env:0.1.0 python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='BAAI/bge-small-zh-v1.5')"

# 3. 导出镜像并打包全部交付物
docker save risk-inspection-env:0.1.0 | gzip > risk-inspection-env_0.1.0_amd64.tar.gz
tar -czf risk_inspection_deploy.tar.gz risk-inspection-env_0.1.0_amd64.tar.gz docker-compose.yml .env.example src config models_cache
```

### 目标机（离线 Linux x64）：导入并运行

```bash
mkdir -p /opt/risk_inspection
tar -xzf risk_inspection_deploy.tar.gz -C /opt/risk_inspection
cd /opt/risk_inspection
gunzip -c risk-inspection-env_0.1.0_amd64.tar.gz | docker load
docker compose up -d
docker compose ps
curl -s http://127.0.0.1:8000/api/v1/health

# 验证容器内可离线加载向量模型（HF_HUB_OFFLINE=1）
docker compose exec risk-inspection python -c "from fastembed import TextEmbedding; m = TextEmbedding('BAAI/bge-small-zh-v1.5'); print('dim =', len(next(m.embed(['房屋租赁']))))"
```

浏览器访问 `http://<主机IP>:8000/` 打开内置控制台；更新 `src/` 或 `config/rules.json` 后执行 `docker compose restart` 即可生效，无需重打镜像。

### 数据保留与清理

容器部署时，以下文件会落在宿主机 `OUTPUT_DIR`（默认 `./output`）：

| 路径 | 内容 | 是否自动清理 |
|---|---|---|
| `output/uploads/project_ledger.xlsx` | 项目台账原始文件 | 否 |
| `output/uploads/small_purchase.xlsx` | 零星采购原始文件 | 否 |
| `output/uploads/metadata.json` | 原始文件名等元数据 | 否 |
| `output/embedding_cache.db` | 向量缓存（`text` 列保存原文） | 否 |

`--ttl` 只回收内存中的任务结果，不会删除上述文件。需要清理时：

```bash
# 停止业务容器后清理，再启动
docker compose stop risk-inspection
rm -rf output/uploads/*
rm -f output/embedding_cache.db
docker compose start risk-inspection
```

如不希望上传文件持久化，可给业务容器增加 tmpfs（容器重启后丢失，`reuse_existing=true` 不能跨重启复用）：

```yaml
    tmpfs:
      - /app/output/uploads:size=512m,mode=1777
```

### 权限排查

- 若 `docker compose logs risk-inspection` 出现 `Permission denied`，确认启动时 `APP_UID:APP_GID` 与宿主机目录属主一致：`stat -c '%u:%g' output`，然后 `APP_UID=<uid> APP_GID=<gid> docker compose up -d`。
- `models_cache/` 必须预先放入模型文件；目录为空会导致离线加载失败（初始化容器只能修顶层目录属主，不能补文件）。
- `init-permissions` 只做非递归 `chown`：如果升级时旧文件属主异常，先停止服务，再手动修正 `output/` 顶层与 `output/uploads/` 的属主后启动（不要对 `/`、`/opt` 等父目录执行）：

  ```bash
  docker compose stop risk-inspection
  chown -R "$(id -u):$(id -g)" output/uploads
  chown "$(id -u):$(id -g)" output
  docker compose start risk-inspection
  ```

- 替代方案：把创建目录与 `chown` 逻辑写进镜像 entrypoint（需 `gosu` 降权并重新构建镜像），可做到单容器零初始化；当前采用一次性 init 容器是为了**免重建镜像**。

## 测试

```bash
python -m pytest -q
```

测试共 66 项，覆盖：金额/日期解析、下浮点折算与时间回退、供应商代码回填、名称提取与同义词、语义向量匹配与聚类、应招未招去重与边界、6 个月窗口与单笔超限 R0、方案 A 零星采购拆单去重合并、全量分母与 0 值补齐、CLI 联动过滤与失败审计、Excel/JSONL/SQLite 输出、配置/Schema 一致性校验，以及 HTTP API 计算组件（异步/同步上传、槽位替换与复用、SSE、Webhook 重试、内存导出、TTL 回收、错误码与内置前端静态资源）。

CI 配置见 `.github/workflows/ci.yml`：自动执行 `pytest`、`docker compose config`，并构建镜像做一次 `/api/v1/health` 健康检查冒烟。

## 已知限制

- “应招未招”目前只有样例台账；真实数据需要按 `columns.project_ledger` 配置列名。
- 名称提取是规则+词典方案，不追求完全准确；`名称提取` 工作表用于人工核对，建议按实际数据补充同义词。
- R2 按服务/工程名称汇总，口径较宽（例如同一单位所有房屋租赁会合并统计），结果需要业务复核；这是规则表本身的筛查口径。
- 4 个 `供应商参与项目查询` 文件是投标明细，当前以主表成交结果为准，未参与核心计数，避免重复。
