# M1 详细设计：资料摄取链路

> 状态：**已确认**（裁决经用户确认于 2026-12-28，已增补 [decisions.md](decisions.md) D24–D27；其余决策可直接实施）。
> 依据：[decisions.md](decisions.md) D1–D21 · [workflow.md](workflow.md) 阶段 0 · [roadmap.md](roadmap.md) M1 与待定清单。
> 覆盖 roadmap 待定清单 **#1（API 形状与 SSE）、#2（SQLite 表结构）、#6（切块与来源引用）、#8（MinerU 集成）**，并给出 #3（FTS5 中文检索实测）的可执行验证方案。
> 关联：issue #1（需求理解与疑点）、issue #2（本设计任务的 Agent Brief）。
> 约束：本文档不修改 `docs/decisions.md`；`src/` 无实现代码（本 issue 仅交付设计）。

## 1. 范围与非目标

**范围内**：项目与上传文件的 REST API、解析任务状态与 SSE 事件、SQLite 全部 M1 表（可执行 DDL）、切块与来源引用格式、检索双通道（写作用 AgentScope 文件工具 / 参数提取用 FTS5 ranked 检索端点，§11）、FTS5 trigram 检索与中文验证方案、MinerU 精准解析集成（Token 管理 / 状态机 / 三类兜底 / ParserProvider 抽象）。

**非目标**（M2/M3 设计，本文不做）：参数清单状态机、大纲与逐章写作 API、经验条目表与提炼时机、docx 导出、前端。相关表结构在 M2 详细设计中另行给出；M1 表结构仅保证向前兼容（见 §7.1 决策 T-6）。

## 2. 术语

| 术语 | 含义 |
|------|------|
| 项目资料 | project_material，写作依据的上传文档 |
| 模板 | template，用户历史方案（结构 + 风格参考，D11） |
| 优秀样例 | exemplar，优秀方案样例（经验提炼来源，D13） |
| 切块（chunk） | 解析后 markdown 按规则切出的最小检索单元 |
| 来源引用（citation） | 切块的出处结构：哪份文档、哪个章节位置、第几块 |
| Provider 任务标识 | MinerU 侧的 batch_id/task_id；仅文件详情响应调试可见，不作为对外 API 契约字段 |
| 解析链路 | 上传 → MinerU 提交 → 轮询 → zip 下载解包 → 校验 → 入库 的总称 |

## 3. 疑点裁决（issue #1 疑点 1 / 2 / 4，已确认）

> 三条裁决于 2026-12-28 经用户确认（裁决 1、2 修订了本设计初稿的建议），已增补 [decisions.md](decisions.md) D24–D26。

### 3.1 疑点 1：「需求」实体未定义 → **「需求」不是独立实体（D24）**

**用户裁决：方案文档（如「特高压组塔方案」）依赖项目资料编写；项目 = 写作目标（名称）+ 项目资料集，不存在独立的「需求」实体。**

- 设计落地：`projects` 表只设 `name`（即写作目标，如「特高压组塔方案」），**不设需求文本字段**；`POST /api/projects` 请求体仅 `name`。D2 的「需求输入」阶段即「创建项目 + 上传项目资料」；`workflow.md` 阶段 2/3 上下文清单中的「项目需求」由**项目名称 + 项目资料（经检索）**承担，M2 上下文构成策略（待定 #4）按此口径执行。
- 若 M2 发现需要更丰富的目标描述（方案类型、客户名等），在 M2 设计中以项目字段扩展，不回退为需求实体。
- 被否：独立需求文本字段（设计初稿建议，被用户裁决取代）；独立 `requirements` 表。

### 3.2 疑点 2：模板之外的图片来源边界 → **资料图片可用于正文（D25，扩展 D7 适用范围）**

**用户裁决：项目材料中的图片可以用于方案中。写作时模型根据检索上下文推测范围内的图片是否可替换模板中的图片：可以则用被检索文档中的图片，否则用模板中的图片；内容生成完成后，用户可根据相关内容自行上传图片修改替换。**

- 设计落地（M1 承担数据支撑；替换判断策略属 M2 提示词与上下文构成，待定 #4）：
  - 切块与图片建立归属关联：`images.chunk_id`（§7、§8）——图片归属于包含/紧邻其引用的切块；
  - 图片感知按双通道分工（§11）：写作智能体（通道一）直接从 md 内联图片引用行感知资料图片；参数候选检索（通道二）的命中结果携带 `images.chunk_id` 关联的图片元数据（§5.3）；
  - 模板图片的章节归组不再单设字段，由切块 `heading_path` 派生（§8.2），支撑 D7 按章节提取；
  - `images.source` 保留 `parsed` / `user_upload` 取值——M3 的「用户上传替换任意正文图片」直接复用，无需迁移。
- D7 的点击替换（上传 / 保留 / 删除）适用范围扩展至**所有正文图片**，不限于模板图片（D25）。
- 被否：资料图片仅可检索不可入正文（设计初稿建议，被用户裁决取代）。

### 3.3 疑点 4：并发与单用户假设 → **按建议确认（D26）**

**用户裁决：同意项目级互斥，不同项目可并行。完整假设：①单用户本地部署（绑定 127.0.0.1，无鉴权）；②项目级任务互斥：同一项目同时最多 1 个在途解析任务（M1）/ 1 条写作流水线（M2），不同项目之间可并行。**

- 对设计的影响：API 无鉴权、无乐观锁/并发控制字段；SSE 按项目一条事件流（§6）；M1 用进程内 `asyncio.Lock`（每项目一把）实现解析互斥，不落库；SQLite 单写者模型与该假设天然匹配（§7.3）。
- 被否：多用户鉴权（MVP 无需求，引入用户模型牵连所有表）；全局任务串行队列（多项目并行无害，不必要的吞吐损失）；数据库级任务锁表（进程单实例，内存锁足够，落库是分布式做法的过度移植）。

## 4. 总体模块结构

M1 实现按此布局动工（本 issue 不编码，仅定结构）：

```
src/solution_writer/
├── main.py              # FastAPI app 组装 + 路由注册（现有占位改造）
├── config.py            # pydantic-settings：MINERU_API_TOKEN、路径、轮询参数（§12）
├── db.py                # 连接管理、PRAGMA、迁移执行（§7.3）
├── migrations/          # 顺序 SQL 迁移脚本（000_init.sql 起）
├── repositories/        # repository 层，隔离 SQL 细节（D15）
│   ├── projects.py  ├── files.py  ├── chunks.py（含 search）  ├── images.py
├── services/
│   ├── ingest.py        # 上传 → 解析编排（状态机推进、互斥锁、对账）
│   ├── chunking.py      # 切块（§8）
│   └── search.py        # 检索查询构造（MATCH + LIKE 回退，§9）
├── parser/
│   ├── base.py          # ParserProvider Protocol + 数据类（§10.6）
│   └── mineru.py        # MinerUProvider（httpx 异步）
├── events.py            # 项目级 SSE 事件总线（§6）
├── api/                 # 路由层（薄，参数校验 + 调 service/repository）
│   ├── projects.py  ├── files.py  ├── search.py  └── sse.py
└── toolkit_assembly.py  # 智能体工具装配：自带 Grep/Read/Glob + search_ranked 薄工具（§11）
scripts/eval_retrieval.py # 检索评测脚本（§9.4）
```

后台解析任务：`asyncio.create_task` 启动的进程内协程，不引入任务队列中间件（单进程、单用户假设下Celery/RQ 是过度设计，被否）。进程重启丢任务由启动对账恢复（§10.3）。

## 5. API 资源形状（待定清单 #1）

### 5.1 设计决策

- **决策**：REST 资源两级结构 `/api/projects/{project_id}/...`；解析任务不设独立资源，作为 `source_files.parse_status` 子状态暴露，经 REST 查询 + SSE 推送两种途径获取。
- **理由**：解析任务的完整生命周期归属单个上传文件，独立任务资源会产生 file↔task 双向关联的同步负担；单用户本地场景没有跨文件任务调度诉求。
- **被否选项**：①独立 `/api/tasks` 资源（任务类型目前仅解析一种，M2 写作任务在 M2 设计中另行裁决，届时若需要再引入统一任务资源）；②解析状态只存内存不入库（进程重启丢状态，违反可恢复要求）。
- 遵循 D17（FastAPI）、D15（repository 层隔离存储细节，路由层不写 SQL）。
- 所有端点无鉴权（§3.3 假设）；响应体 JSON（除图片二进制与 multipart 上传）。

### 5.2 资源与端点总览

| 方法 | 路径 | 语义 | 成功码 |
|------|------|------|--------|
| POST | `/api/projects` | 创建项目（名称即写作目标，裁决 3.1） | 201 |
| GET | `/api/projects` | 项目列表 | 200 |
| GET | `/api/projects/{pid}` | 项目详情（含文件汇总计数） | 200 |
| PATCH | `/api/projects/{pid}` | 更新名称 | 200 |
| DELETE | `/api/projects/{pid}` | 删除项目（级联文件、切块、图片与磁盘产物；存在非终态文件时 409） | 204 |
| POST | `/api/projects/{pid}/files` | multipart 上传文件，**创建即自动触发解析** | 202 |
| GET | `/api/projects/{pid}/files` | 文件列表（含解析状态与计数） | 200 |
| GET | `/api/projects/{pid}/files/{fid}` | 文件详情（解析状态、错误、产物路径） | 200 |
| POST | `/api/projects/{pid}/files/{fid}/reparse` | 失败文件重新解析（§10.4） | 202 |
| DELETE | `/api/projects/{pid}/files/{fid}` | 删除文件（级联切块、图片与磁盘产物；非终态 409） | 204 |
| GET | `/api/projects/{pid}/files/{fid}/markdown` | 获取解析后 markdown 原文 | 200 |
| GET | `/api/projects/{pid}/images` | 图片元数据列表 | 200 |
| GET | `/api/projects/{pid}/images/{img_id}/content` | 图片二进制（`images/*` 按 content-type） | 200 |
| POST | `/api/projects/{pid}/search` | FTS5 ranked 关键词检索（通道二：参数候选提取与溯源；M1 验收入口） | 200 |
| GET | `/api/projects/{pid}/events` | SSE 事件流（§6） | 200 (text/event-stream) |

### 5.3 端点明细

#### 项目

```http
POST /api/projects
{"name": "特高压组塔方案"}
→ 201 {"id": "<uuid4hex>", "name": "特高压组塔方案",
       "created_at": "2026-12-28T14:00:00Z", "updated_at": "..."}
```

- `name` 必填非空，即写作目标（裁决 3.1：无独立需求实体，方案依据项目资料编写）。
- `GET /api/projects` → `{"items": [Project…], "total": n}`，按 `created_at` 倒序。
- `GET /api/projects/{pid}` 详情额外含：`{"files": {"total": n, "by_parse_status": {"completed": 2, …}}}`。
- `PATCH` 请求体仅 `name`；空 `name` 返回 422。
- `DELETE`（项目）：项目内存在非终态解析文件（`pending/uploaded/submitted/parsing`）时返回 409 `project_busy`——不做强制删除，也不做「先取消再删」（避免与解析协程竞争写盘）；全终态时 service 层先删磁盘目录 `data/projects/{pid}/`，再删库行（外键级联）。
- **被否**：显式「取消解析」端点（MVP 不做任务取消；用户等待终态后删除，单用户场景可接受）。

#### 文件上传与解析

```http
POST /api/projects/{pid}/files
Content-Type: multipart/form-data
  file: <binary>                     # 必填
  category: project_material         # 必填 ∈ project_material | template | exemplar
→ 202 {"id": "<uuid4hex>", "project_id": "<pid>", "category": "project_material",
       "original_filename": "需求书.pdf", "parse_status": "pending",
       "file_size": 1048576, "mime_type": "application/pdf",
       "markdown_path": null, "created_at": "...", "updated_at": "..."}
```

- 文件名净化：`original_filename` 一律取 `Path(...).name`（剥离任何路径成分，防目录穿越——Windows 上 `pathlib` 拼接绝对路径会整体替换基路径）；净化后为空 → 422 `invalid_filename`。落盘路径由系统生成的 `fid` 构成，文件名仅作展示名。
- 上传校验顺序：项目存在（404）→ `category` 合法（422 `invalid_category`）→ 文件名后缀白名单 `.pdf .doc .docx .ppt .pptx .jpg .jpeg .png`（415 `unsupported_type`）→ 大小 ≤ 200MB（413 `file_too_large`，MinerU 硬限）。
- `MINERU_API_TOKEN` 缺失**不拒绝上传**：文件正常入库（202），解析编排启动时发现 token 缺失 → 直接置 `failed(parse_unavailable)` 并推 SSE 失败事件（§10.1），配置后 reparse 即可。
- 202 语义：文件已受理，解析异步进行；进度经 `GET …/files/{fid}` 与 SSE 获取。
- 磁盘布局：源文件存 `data/projects/{pid}/files/{fid}/{original_filename}`；解析产物存 `data/projects/{pid}/files/{fid}/parsed/`（§10.5）。
- **被否**：①显式「开始解析」端点（多一次交互；MVP 用户预期上传即解析）；②多文件合批提交 MinerU（单文件单 batch 失败隔离清晰、SSE 进度按文件粒度，且用户上传本身就是逐个动作）；③文件直传 URL 模式（MinerU URL 模式要求公网可访问地址，本地文件不可行——必须走 file-urls 上传流，§10.2）。

```http
GET /api/projects/{pid}/files
→ 200 {"items": [{"id": "…", "category": "…", "original_filename": "…",
                  "parse_status": "completed", "file_size": …,
                  "chunk_count": 42, "image_count": 7,
                  "created_at": "…", "updated_at": "…"}]}
```

- M1 不分页，全量返回（单用户数据量小；M2 若项目文件数增长再引入 limit/offset）。

```http
GET /api/projects/{pid}/files/{fid}

```http
GET /api/projects/{pid}/files/{fid}
→ 200 {<同上条目字段>,
       "parse_error_code": null,          # failed 时为 §10.4 错误码
       "parse_error_message": null,       # 含 Provider 侧 err_msg / trace_id
       "middle_json_available": true,
       "mineru_batch_id": null}           # 注意：调试可见但不作为 API 契约（§10.6）
```

- **被否**：`GET /files/{fid}/chunks` 切块列表端点（调试可用 `sqlite3` CLI 直查 + `search` 端点覆盖，控制 API 面积）。

- `DELETE`（文件）：`parse_status` 为非终态（`pending/uploaded/submitted/parsing`）时返回 409 `file_busy`（解析在途或排队；MVP 不做取消，与项目删除语义一致）；终态时删库行（级联切块、图片）与磁盘目录 `data/projects/{pid}/files/{fid}/`。

#### markdown / 图片 / 检索

```http
GET /api/projects/{pid}/files/{fid}/markdown
→ 200 text/markdown; charset=utf-8            # completed 才可用，否则 409 parse_not_completed
```

```http
GET /api/projects/{pid}/images
→ 200 {"items": [{"id": "…", "source_file_id": "…", "zip_entry_name": "images/abc.jpg",
                  "width": 800, "height": 600, "page_no": 3,
                  "chunk_id": "…",                  # 归属切块（章节语义经切块 heading_path 派生）；可为 null
                  "source": "parsed", "created_at": "…"}]}
GET /api/projects/{pid}/images/{img_id}/content
→ 200 image/jpeg（磁盘 `stored_path` 文件内容）
```

```http
POST /api/projects/{pid}/search
{"query": "核心交换机 型号", "top_k": 5, "category": null}
→ 200 {"hits": [{"source_file_id": "…", "category": "project_material",
                 "original_filename": "需求书.pdf", "heading_path": "2.1 网络架构",
                 "chunk_index": 5, "page_numbers": "3,4",
                 "citation": "[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #5]",
                 "text": "本项目采用…核心交换机 S12700E-8…", "score": 0.47,
                 "images": [{"id": "…", "zip_entry_name": "images/topo.png",
                             "width": 800, "height": 600}]}]}
```

- `query` 必填非空；`top_k` 默认 5、上限 20；`category` 可选过滤（枚举同上传）。score 为 `-bm25` 越大越相关（§9.2）。
- 每个命中附带其关联图片元数据（经 `images.chunk_id`，裁决 3.2）——参数提取时可感知图片上下文。无关联图片时 `images` 为空数组。
- 本端点是**通道二**（§11.2）的 API 入口；写作智能体的检索走通道一文件工具（§11.1），不经此端点。M1 全程可用它验证 ranked 检索命中（roadmap M1 验收）。

### 5.4 错误响应（统一格式）

```json
{"error": {"code": "project_not_found", "message": "项目不存在: <pid>"}}
```

| HTTP | code | 场景 |
|------|------|------|
| 404 | `project_not_found` / `file_not_found` / `image_not_found` | 路径资源不存在 |
| 409 | `parse_not_completed` / `project_busy` / `file_busy` / `parse_not_failed` | markdown 未就绪 / 项目有非终态文件 / 文件解析非终态 / reparse 目标非 failed |
| 413 | `file_too_large` | 上传超 200MB |
| 415 | `unsupported_type` | 后缀不在白名单 |
| 422 | `invalid_category` / `invalid_filename` / `validation_error` | 枚举非法 / 文件名净化后为空 / pydantic 校验失败 |
| 500 | `internal_error` | 未预期异常（记录日志，不泄漏栈） |

FastAPI 全局 exception handler 输出上述格式；pydantic `RequestValidationError` 映射为 422 `validation_error`。

## 6. SSE 事件协议（待定清单 #1 / D16）

### 6.1 设计决策

- **决策**：每项目一条事件流 `GET /api/projects/{project_id}/events`（`text/event-stream`），事件仅作**通知**，状态真相在 REST；不实现事件持久化与断线回放。
- **理由**：单用户本地直连（无反向代理丢连问题），SSE 断开即重连，重连后客户端以 `connected` 快照 + REST 对账补齐状态，回放机制的复杂度（事件表、游标、过期清理）无对应收益。D16 的「单向流」语义在此粒度最简。
- **被否选项**：①事件落库 + `Last-Event-ID` 回放（复杂度见上；若 v2 部署到内网经代理再评估）；②WebSocket（D16 明确不做）；③每文件独立事件流（连接数翻倍，项目粒度足够）。

### 6.2 事件格式与类型

```
id: <项目内单调递增整数，每连接从 0 起>
event: <类型>
data: <单行 JSON payload>
```

| event | 触发时机 | payload |
|-------|----------|---------|
| `connected` | 连接建立后立即 | `{"snapshot": [{"file_id": "…", "parse_status": "parsing"}]}`（该项目全部非终态文件；全终态为空数组） |
| `file.parse.status` | parse_status 迁移 | `{"file_id": "…", "parse_status": "submitted", "original_filename": "…"}` |
| `file.parse.progress` | 收到 MinerU running 进度 | `{"file_id": "…", "extracted_pages": 12, "total_pages": 45}` |
| `file.parse.completed` | 校验通过入库完成 | `{"file_id": "…", "chunk_count": 42, "image_count": 7, "degraded": false}`（degraded=middle.json 缺失，§10.5） |
| `file.parse.failed` | 状态机进入 failed | `{"file_id": "…", "parse_error_code": "poll_timeout", "parse_error_message": "…", "retryable": true}` |
| `heartbeat` | 每 15s | `{}` |

### 6.3 语义约定

- **错误语义**：解析失败是业务事件（`file.parse.failed`），不是 SSE 连接错误；连接级异常直接断流，客户端重连即可。服务端不发送 `event: error`。
- **重连**：客户端重连后收到新 `connected` 快照；`Last-Event-ID` 头被忽略（id 仅用于连接内排序去重）。断线期间错过的事件不做补偿——状态以 REST 为准。
- **投递语义**：进程内 `asyncio.Queue` 广播，尽力而为（at-most-once）；未订阅连接期间发生的状态变化由 `connected` 快照兜底可见。
- **生命周期**：项目删除（仅全终态允许，§5.3）后该事件流由服务端关闭；服务关闭时流随进程终止（客户端重连得到连接拒绝，属预期）。
- 开发注意：`uvicorn --reload` 会随代码变更重启进程并中断在途解析（由启动对账恢复，§10.3）；长解析验证时用不带 reload 的启动方式。

## 7. SQLite 表结构（待定清单 #2 / D15）

### 7.1 设计决策

- **T-1 决策**：SQLite 单库 `data/solution_writer.db`，M1 五组对象：`projects` / `source_files` / `chunks`(+FTS) / `images` / `app_meta`。WAL 模式 + 外键开启。
- **T-2 决策**：主键用 `uuid4().hex` 文本（`chunks` 除外，用 INTEGER rowid 作为 FTS5 外部内容锚点）。UUID 避免 SQLite 自增锁与合并冲突，且 ID 可在创建前生成（落盘路径可先定）。被否：自增整数主键（ID 须先落库才能定磁盘路径，且导入/合并不便）。
- **T-3 决策**：FTS5 采用**外部内容表**（`content='chunks'`）+ 三触发器同步（已在本机 SQLite 3.50.4 验证 MATCH/LIKE/删除/integrity-check 全通过）。支持 `DELETE` 级联后索引一致（文件重解析、删除项目场景必需）。
  - 被否：①contentless（`content=''`）——3.43 前不支持删除，且依赖 `contentless_delete` 增加理解成本；②`detail=none`——失去短语查询能力；③独立 chunks 元数据表 + FTS 仅存文本再 JOIN——外部内容表本身就是该方案，无需双表。
- **T-4 决策**：时间戳一律 `TEXT` ISO8601 UTC（`YYYY-MM-DDTHH:MM:SSZ`）。SQLite 无原生日期类型，文本 ISO 格式可比较可排序。被否：REAL/INTEGER 时间戳（机器友好但直查库调试时不可读）。
- **T-5 决策**：MinerU 标识（`mineru_batch_id`/`mineru_task_id`）存 `source_files` 列但不进 API 契约（§5.3 详情响应仅调试可见）。理由：§10.6 Provider 抽象要求 MinerU 概念不泄漏到上层；列留存供故障排查与进程重启恢复轮询（§10.3）。
- **T-6 决策**：参数表 / 章节表 / 经验条目表**不在 M1 建**（M2 设计给出），但 M1 表已为其预留兼容点：`projects` 可平移加 `status` 列；`chunks.citation` 字段组合（§8.3）即 D12 参数溯源的出处结构；`images.chunk_id` 归属关联支撑 D7 按章节归组与 D25 图片引用。迁移机制（§7.3）保证加列平滑。

### 7.2 DDL（可执行）

> 交付于 `src/solution_writer/migrations/000_init.sql`，启动时按 §7.3 执行。连接级 PRAGMA（WAL 等）由 `db.py` 在**事务外**设置、不写入迁移文件——`PRAGMA journal_mode` 不能在事务内执行，与「每文件一个事务」的迁移执行器冲突。以下 DDL 已在本机 SQLite 3.50.4 文件库逐字执行验证（触发器 / 级联 / CHECK）。

```sql
-- 000_init.sql
CREATE TABLE projects (
    id          TEXT PRIMARY KEY,                    -- uuid4 hex
    name        TEXT NOT NULL,                       -- 写作目标，如「特高压组塔方案」（3.1：无需求实体）
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE source_files (
    id                  TEXT PRIMARY KEY,            -- uuid4 hex
    project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    category            TEXT NOT NULL CHECK (category IN
                          ('project_material', 'template', 'exemplar')),
    original_filename   TEXT NOT NULL,
    stored_path         TEXT NOT NULL,               -- data/projects/{pid}/files/{fid}/<filename>
    file_size           INTEGER NOT NULL,
    mime_type           TEXT NOT NULL,
    parse_status        TEXT NOT NULL DEFAULT 'pending'
                        CHECK (parse_status IN ('pending', 'uploaded', 'submitted',
                                                'parsing', 'completed', 'failed')),
    parse_error_code    TEXT,            -- §10.4 错误码；非 failed 为 NULL
    parse_error_message TEXT,            -- 含 Provider err_msg / trace_id
    mineru_batch_id     TEXT,            -- T-5：申请上传链接成功即落库（恢复轮询依赖）
    mineru_task_id      TEXT,
    full_zip_url        TEXT,            -- done 后可下载的结果包地址
    markdown_path       TEXT,            -- data/.../parsed/full.md；completed 非空
    middle_json_path    TEXT,            -- data/.../parsed/middle.json；可缺失（degraded）
    model_version       TEXT NOT NULL DEFAULT 'vlm',
    parse_started_at    TEXT,
    parse_finished_at   TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX idx_source_files_project ON source_files(project_id, created_at);

-- 检索切块（FTS5 外部内容表；chunk_id 即本表 rowid）
CREATE TABLE chunks (
    id             INTEGER PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_file_id TEXT NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
    chunk_index    INTEGER NOT NULL,                 -- 文件内 0 起序号
    heading_path   TEXT NOT NULL DEFAULT '',         -- '2.1 网络架构 > 2.1.2 拓扑'
    page_numbers   TEXT NOT NULL DEFAULT '',         -- '3,4'；middle.json 缺失时为 ''
    char_start     INTEGER NOT NULL DEFAULT 0,       -- 在 full.md 中的字符区间（调试/对齐用）
    char_end       INTEGER NOT NULL DEFAULT 0,
    text           TEXT NOT NULL,                    -- 切块正文（原文，展示用）
    UNIQUE (source_file_id, chunk_index)
);
CREATE INDEX idx_chunks_project ON chunks(project_id);
-- source_file_id 前缀查询已由 UNIQUE (source_file_id, chunk_index) 覆盖，不单建索引

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text,                                          -- trigram 模式读 chunks.text
    content = 'chunks',
    content_rowid = 'id',
    tokenize = 'trigram'
);

CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE images (
    id              TEXT PRIMARY KEY,                -- uuid4 hex
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_file_id  TEXT NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
    stored_path     TEXT NOT NULL,                   -- data/.../parsed/images/abc.jpg
    zip_entry_name  TEXT NOT NULL,                   -- zip 内相对路径（与 markdown 引用对照）
    markdown_ref    TEXT,                            -- full.md 中出现的引用串（尽力填充）
    width           INTEGER,
    height          INTEGER,
    page_no         INTEGER,
    chunk_id        INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
                    -- 归属切块（3.2：检索命中返回关联图片；章节归组由切块 heading_path 派生）
                    -- 未被任何 markdown 引用的图片为 NULL
    source          TEXT NOT NULL DEFAULT 'parsed'
                    CHECK (source IN ('parsed', 'user_upload')),   -- 3.2：M3 手动上传替换预留
    created_at      TEXT NOT NULL
);
CREATE INDEX idx_images_project ON images(project_id);
CREATE INDEX idx_images_file ON images(source_file_id);

CREATE TABLE app_meta (                            -- 运行期键值：FTS 分词器记录（§9.3）等
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

### 7.3 迁移与访问约定

- **迁移机制**：`PRAGMA user_version` 记录库内版本；`migrations/` 下顺序 SQL 文件（`000_init.sql`、`001_*.sql`…），`db.py` 启动时依次执行未应用者（每文件一个事务；迁移文件内不写 PRAGMA）。jieba 切换是唯一预期的大迁移（§9.3），表现为新增 `001_jieba.sql`（加 `text_tokenized` 列 + 重建 FTS）。
- **连接管理**：`sqlite3` 同步驱动；FastAPI 路由用 `def`（线程池）+ `threading.local` 每线程连接；解析后台协程的 DB 操作经 `asyncio.to_thread` 走同一入口。每连接设置 `PRAGMA foreign_keys = ON` 与 `PRAGMA busy_timeout = 5000`（WAL 下读写并发的写锁等待兜底）；`PRAGMA journal_mode = WAL` 为库级持久属性，`db.py` 在库创建/迁移前（事务外）设置一次即可，重复设置幂等。
- **并发模型**（配合裁决 3.3）：WAL 支持并发读 + 单写；写操作短事务（repository 层不做跨语句长事务，解析编排的批量写入放在单个事务内完成）。
- **隔离**：SQL 只存在于 `repositories/` 与 `migrations/`（D15）；service/api 层只见 repository 接口。

## 8. 切块策略与来源引用（待定清单 #6 / D9）

### 8.1 切块输入与判定规则

**决策**：以 `full.md` 为切块主文本源（标题、段落、表格已是成品 markdown），`middle.json` 仅用于**页码对齐**（content_list 段落与 md 段落按出现顺序一一对应，顺序映射 `page_idx`）。
- 理由：md 的标题层级天然给出 `heading_path`；middle.json 的 table 节点是 HTML 片段，转 md 反而引入二次加工。对齐失败（文本匹配度低于阈值或文件缺失）时页码置空——D12 溯源以「文档 + 章节路径 + 块序号」为主，页码是加分项。
- 被否：以 content_list_v2.json 为主源（需自行拼装 md 表格与标题，重复 MinerU 已做的转换）。

**切块算法**（`services/chunking.py`，规则可单测）：

1. 解析 `full.md` 标题树（ATX 标题 `#`–`####`；`#####` 及更深并入当前节，不新增层级）。
2. 每个标题节内按段落（空行分隔）聚合：**目标块长 400–800 中文字符**，超过 1000 字符的段落按句子边界（`。！？`）切分后重组。
3. 表格独立成块（不与段落混合）；超过 1000 字符的表格按行切分，块尾标注 `[表格分片 i/n]`。
4. 图片引用行（独立成行的 `![…](images/…)` 与段落内行内引用）不进入文本块——独立行整行剔除，行内引用剔除引用本身、保留段落其余文本；图片实体由 zip `images/` 目录登记进 `images` 表，并**归属当前切块**（填 `images.chunk_id`；未被任何引用的图置 NULL）。
5. 短节（节内容 < 50 字符）并入前一块（`heading_path` 沿用前块）；文档首个短节保留为独立块。
6. 无标题文档整体视为一个隐式节，按规则 2 聚合。
7. 块字段：`heading_path`（`>` 连接的标题链）、`chunk_index`（文件内 0 起）、`char_start/char_end`（在 full.md 中的区间）、`page_numbers`（对齐结果，逗号分隔）。

粒度取值依据：400–800 字符 ≈ FTS 命中块可供写作智能体直接引用的完整语义单元；实测调优窗口 ±200 字符，评测脚本（§9.4）以参数化方式支持复跑。

**被否选项**：①固定字符窗口滑切（无标题语义，heading_path 失真）；②单段落一块（中文技术段落普遍过短，碎块降低检索召回）；③语义切块（需 embedding 或 LLM 参与，违反 MVP 零向量约束）。

### 8.2 图片与切块关联（章节归组）

每张图片经规则 4 归属其引用所在切块（`images.chunk_id`），章节信息由切块的 `heading_path` 派生——模板图片由此获得「所属章节」语义（支撑 D7 右栏按章节提取，M3 消费），资料图片同样获得位置语境（支撑裁决 3.2：写作时模型据检索上下文判断图片可用性与替换关系）。

### 8.3 来源引用格式（citation）

**决策**：citation 是结构化对象 + 单一展示串，全链路（search API、通道二 `search_ranked` 工具、M2 参数溯源）共用同一构造函数。

```python
Citation = {
    "source_file_id": str,     # 关联 source_files
    "category": str,           # project_material | template | exemplar
    "original_filename": str,
    "heading_path": str,       # '2.1 网络架构'
    "chunk_index": int,
    "page_numbers": str,       # '3,4'，可能为 ''
}
citation_display = "[来源: {category中文}/{original_filename} > {heading_path} > #{chunk_index}]"
# 例：[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #5]
#     [来源: 模板/XX园区方案.docx > 3.2 网络设计 > #12]
```

- `category中文` 映射：project_material→项目资料、template→模板、exemplar→优秀样例。
- 展示串面向 LLM 提示词与前端直接渲染；结构化字段供 M2 参数表存「来源出处」（D12）。
- 被否：仅展示串（M2 参数溯源需要结构化字段入库）；仅结构化对象（LLM 提示词需要即读即用的引用串）。

## 9. FTS5 检索设计与中文验证方案（关联待定 #3）

> 定位：本节是**通道二**（D27）——确定性 ranked 检索，服务参数候选提取（D12）与溯源。写作智能体的主检索路径是通道一（§11.1，AgentScope 自带文件工具直查 markdown 全文），不经本节实现。

### 9.1 查询语义与短词回退

**决策**：查询入口做词条切分（空白分隔），按长度分流——

- 词条 ≥ 3 字符：进 FTS5 `MATCH`（trigram 天然按 3-gram 拆解中文整词，本机已验证「交换机」「数据库选型」命中）。
- 词条 < 3 字符（如「带宽」「工期」）：**MATCH 必返回空**（trigram 硬约束，实测确认），回退 `LIKE '%词%'` 查 `chunks.text`（外部内容表拥有原文列，实测可用）。
- 混合查询语义：MATCH 结果与各短词 LIKE 结果取**交集**（AND 语义）；全部词条 < 3 字符时纯 LIKE（无 bm25 排序，按 `chunk_index` 返回）。
- 排序：有 MATCH 时按 `bm25(chunks_fts)` 升序（值越小越相关），对外 score = `-bm25`。
- 该分流逻辑封装在 `repositories/chunks.py::search()`，REST 端点与通道二 `search_ranked` 工具共用（§11.2）。

被否：①查询侧 jieba 预分词后拼 MATCH（trigram 不需要分词，2 字词问题不在分词而在 3-gram 下限）；②2 字词直接丢弃（「带宽」「工期」是参数确认高频词，丢弃不可接受）。

### 9.2 检索结果契约

见 §5.3 search 端点响应。通道二的 `search_ranked` 薄工具（§11.2）返回相同 hit 结构；通道一（写作）走文件工具直查 md，不经此结构。

### 9.3 jieba 后备方案（触发后执行）

FTS5 无现成 jieba tokenizer（Python 标准库 `sqlite3` 不暴露 FTS5 自定义 tokenizer 的 C API），后备方案为**双侧预分词**：

- `chunks` 表增列 `text_tokenized TEXT`（`001_jieba.sql` 迁移）；FTS 改建为 `fts5(text_tokenized, content='chunks', content_rowid='id', tokenize='unicode61')`（unicode61 对 CJK 不切词，因此索引源必须是分词后空格串）。
- 入库：`" ".join(jieba.cut(text))` 写 `text_tokenized`（触发器同步逻辑同步改列）；查询：query 同样分词后 MATCH。
- `chunks.text` 保持原文不变——citation、展示、LIKE 回退均不受影响；差异全部封装在 chunks repository。
- 切换方式：`app_meta['fts_tokenizer']` 记录当前模式（`trigram`/`jieba`）；启动时与配置比对，不一致则执行迁移并全量重建索引（chunks 原文在库，重建无损）。

### 9.4 中文检索验证方法（M1 内执行，量化达标线）

**语料**：真实中文技术文档 2–3 份（含参数表与章节结构，建议 1 份 PDF + 1 份 Word），经完整链路入库。

**查询集**：30 条，三类各 10 条——①中文术语（≥3 字，如「核心交换机」「消防联动」）；②中文短词（2 字，如「带宽」「工期」）；③型号/数字参数（如「S12700E」「90 天」）。每条标注期望命中的文件与章节（`queries.json`：`{id, query, expect_file, expect_heading}`）；「期望块」定义为 `expect_heading` 章节内的任意切块，命中即算（不做块级标注）。

**指标与达标线**（`scripts/eval_retrieval.py` 输出逐条命中与汇总）：

| 指标 | 定义 | 达标线 |
|------|------|--------|
| top-5 命中率 | 期望文件+章节的块出现在 top-5 的查询占比 | ≥ 80% |
| 参数溯源命中率 | 期望块出现在 top-3 的查询占比 | ≥ 90% |
| 短词回退命中率 | 2 字词查询经 LIKE 回退后 top-5 命中占比 | ≥ 70% |

**jieba 触发条件**：任一指标不达标 → 按 §9.3 切 jieba 重跑同评测；jieba 全达标则切换并在验收记录中留存两组数据；仍不达标则停止迭代，将实验数据升级为决策议题（混合检索 v2，不在 M1 范围内解决）。

## 10. MinerU 集成（待定清单 #8 / D10）

### 10.1 Token 与配置管理

- `MINERU_API_TOKEN` 存 `.env`（gitignored），经 pydantic-settings 加载；仓库补 `.env.example` 模板（本 issue 不建文件，实现时随代码提交）。
- **缺失行为**：`POST /files` 不拒绝上传——文件入库为 `failed`（`parse_error_code=parse_unavailable`，message 给出配置指引），SSE 推 failed 事件。理由：上传意图值得保留（文件已在库，配置后 reparse 即可），直接 503 会丢用户输入。
- 其余 MinerU 参数（§10.2）为 `config.py` 默认值，不暴露给用户：`model_version='vlm'`（官方推荐，支持 pdf/word/ppt/图片）、`language='ch'`、`enable_formula=true`、`enable_table=true`、`is_ocr=false`（自动识别，扫描件效果不佳时手动 reparse 再议）。
- 免费额度 2000 页/日：`quota_exceeded` 错误码单独标识（§10.4），提示次日重试。

### 10.2 调用链（端点已按官方 SDK 源码核实）

Base `https://mineru.net/api/v4`，`Authorization: Bearer {token}`，业务包裹 `{"code": 0, "msg": …, "data": …, "trace_id": …}`（code≠0 即错误）：

```
① POST /file-urls/batch        {"files": [{"name": "需求书.pdf"}], "model_version": "vlm",
                                "language": "ch", "enable_formula": true, "enable_table": true}
   → data.batch_id + data.file_urls[0]（预签名上传地址）
② PUT  <file_urls[0]>          文件原始字节（无鉴权头）→ parse_status: uploaded
                               （唯一规则：uploaded = PUT 完成；申请链接成功后仍是 pending，见 §10.3 迁移表）
③ 轮询 GET /extract-results/batch/{batch_id}
   → data.extract_result[0]: {task_id, state, file_name, full_zip_url,
                              err_code, err_msg, extract_progress{extracted_pages, total_pages}}
   state ∈ waiting-file | uploading | pending | running | converting | done | failed
④ GET  <full_zip_url>          下载结果 zip → 校验 → 解包（§10.5）
```

- 单任务查询 `GET /extract/task/{task_id}` 保留不用（batch 轮询已覆盖；少一条代码路径）。
- **单文件单 batch**：batch 上限 200 文件是批量场景能力，本项目逐个上传天然单文件；失败隔离与 SSE 进度粒度因此最简（§5.3 被否项②）。
- 超时基线：HTTP 请求超时 30s（读 120s）、上传 300s、下载 300s（对齐官方 SDK 取值）；轮询节奏见 §10.3。
- 限制（官方教程口径）：单文件 ≤ 200MB、≤ 600 页，免费额度 2000 页/日（政策性数字实现期以官方文档复核；超限统一由 §10.4 的 `file_too_large` / `page_limit_exceeded` / `quota_exceeded` 兜底，不影响设计结构）；上传链接申请时带完整文件名（含后缀）以提高校验成功率。

### 10.3 解析状态机与轮询

`source_files.parse_status` **迁移表**（唯一权威定义；单向，除 reparse 外不可逆）：

| 前状态 | 事件 | 后状态 |
|--------|------|--------|
| pending | 上传链接申请 + PUT 完成 | uploaded |
| uploaded | MinerU 检测到任务（轮询返回 uploading/pending） | submitted |
| submitted | MinerU running / converting（视作解析中） | parsing |
| parsing | done + zip 下载解包校验通过（§10.5） | completed |
| pending / uploaded / submitted / parsing | 任一步失败（§10.4 三类场景） | failed |
| failed | `POST …/reparse`（重走全流程，生成新 batch_id 覆写） | pending |

- 状态时点唯一规则：**`uploaded` = 文件字节已 PUT 到预签名地址完成**；申请链接成功（`mineru_batch_id` 落库）后文件仍是 `pending`。
- MinerU state → 本地状态映射：`waiting-file→uploaded`（PUT 完成、等检测）；`uploading/pending→submitted`；`running/converting→parsing`；`done→completed`（校验通过后）；`failed→failed`。

- **轮询节奏**：间隔 3s 起，每次 ×1.5，封顶 15s；单文件轮询上限 `max_poll_seconds=1800`（默认，可配置；对齐官方 SDK 默认 1800s）。
- **互斥**（裁决 3.3）：每项目一把 `asyncio.Lock`，同一项目同时最多一个文件在解析；其余文件保持 `pending` 等锁。
- **进程重启对账**（startup hook）：扫描全部非终态文件，按迁移表唯一裁决——
  - `uploaded / submitted / parsing`（PUT 已确认完成，必然已有 batch_id）→ **恢复轮询**：用存量 batch_id 续查，不动 MinerU 侧任务、不重复消耗额度；
  - `pending`（未确认 PUT：等锁排队、中断在申请链接前或 PUT 中断）→ **重新触发解析流程**（与其他任务一起竞争项目锁，新 batch_id 覆写旧值）；被遗弃的旧 batch 若从未收到文件（waiting-file）不消耗解析额度，可安全置之不理；
  - `completed / failed` → 跳过。
  - 被否：①一律置 `failed(interrupted)`（等锁文件从未开始解析，置失败语义错误且强迫用户逐个重试）；②对 pending 恢复存量 batch 轮询（PUT 未确认完成，可能对空 batch 空轮询至超时，白占互斥锁半小时）。
- 解析协程日志：每文件一条结构化日志（batch_id、状态迁移序列、耗时），落 `data/logs/ingest.log`（gitignored）。

### 10.4 兜底策略（三类场景）

错误码统一落 `parse_error_code` / `parse_error_message`（含 MinerU `err_msg` 与 `trace_id`），`retryable` 仅为 UI 提示语义，所有 failed 均可 `POST …/reparse`（重新走全流程，生成新 batch_id；目标非 failed 态返回 409 `parse_not_failed`）。

**场景 ①提交失败**（申请上传链接 / PUT / 提交后立即 failed）：

| 子类 | 判定 | 动作 |
|------|------|------|
| 网络错误 / HTTP 5xx / 429 | httpx 网络异常或状态码 | 指数退避重试 3 次（1s/4s/16s），仍败 → `submit_failed`（retryable） |
| 鉴权失败 | code→AuthError（401/token 无效） | 不重试 → `auth_failed`，message 提示检查 `MINERU_API_TOKEN` |
| 参数错误 | code→ParamError | 不重试 → `param_error`（属实现缺陷，message 附 trace_id） |
| 文件超限 | code→FileTooLarge/PageLimitError | 不重试 → `file_too_large` / `page_limit_exceeded`（上传校验已挡大半，此处兜底 MinerU 侧判定） |
| 额度耗尽 | code→QuotaExceededError | 不重试 → `quota_exceeded`，提示每日 2000 页免费额度 |

**场景 ②轮询超时**（超过 `max_poll_seconds` 未到终态）：

- → `poll_timeout`（retryable）。轮询协程退出，`mineru_batch_id` 保留。
- **决策**：不提供手动「恢复轮询」API，恢复路径仅有 reparse（需要更长轮询时先调大 `max_poll_seconds` 配置）。理由：超时即 failed 保持状态机单向简洁；单用户场景人工调参成本低；自动恢复轮询端点引入 `failed→parsing` 逆向迁移，复杂度大于收益。进程重启场景的恢复轮询（§10.3）不受此影响——那是服务自身生命周期管理，不是用户操作。
- 被否：resume-poll 端点（见上）；超时自动 reparse（无人值守下循环消耗额度，风险大于收益）。

**场景 ③解析结果不完整**（zip 校验不过，规则见 §10.5）：

- 必需项缺失（R1/R2）→ `incomplete`（retryable，通常为瞬时损坏，reparse 重试）；`mineru_failed`（MinerU 侧 state=failed）单独成码，err_msg 透传。
- 尽力项缺失（R3/R4）不失败：middle.json 缺 → `completed` 且 `degraded=true`（页码置空）；图片引用悬空 → 不阻断不告警（MinerU 输出一致性通常有保证，逐图校验收益低于复杂度，被否）。
- 下载/解包 IO 异常 → `internal_error`（retryable）。

### 10.5 zip 完整性校验与落盘布局

下载到临时文件（200MB 上限不入内存）后校验，再解包到最终目录：

| 规则 | 级别 | 内容 |
|------|------|------|
| R1 | 必需 | `full.md` 存在、UTF-8 可读、可见字符 ≥ 10 |
| R2 | 必需 | zip 可解包（`zipfile.BadZipFile` 即败）；条目路径无 `..` 越界（防 zip 路径穿越） |
| R3 | 尽力 | `middle.json` 存在 → 页码对齐（§8.1）；缺失 → degraded |
| R4 | 尽力 | `images/` 目录与 markdown 图片引用清单读取成功；不做逐图一致性校验 |

落盘布局（`stored_path`/`markdown_path` 等列指向）：

```
data/projects/{pid}/files/{fid}/
├── {original_filename}        # 上传源文件
└── parsed/
    ├── full.md                # R1
    ├── middle.json            # R3（可缺）
    └── images/*.jpg|png       # 按 zip 内 images/ 原名落盘
```

### 10.6 ParserProvider 抽象（本地部署切换预留，D10）

```python
# parser/base.py
class ParseOptions(TypedDict, total=False):
    model_version: str; language: str
    enable_formula: bool; enable_table: bool

class ProviderState(StrEnum):
    QUEUED = "queued"; RUNNING = "running"; DONE = "done"; FAILED = "failed"

@dataclass
class ParseProgress:
    extracted_pages: int; total_pages: int

@dataclass
class ParsePollResult:
    state: ProviderState
    progress: ParseProgress | None      # RUNNING 时可能提供
    zip_url: str | None                 # DONE 时必填
    error_code: str | None; error_message: str | None   # FAILED 时必填

class ParserProvider(Protocol):
    async def submit(self, file_path: Path, filename: str, options: ParseOptions) -> str: ...
        # 返回 provider 任务标识；实现内部自行落 batch_id/task_id 概念
    async def poll(self, provider_task_id: str) -> ParsePollResult: ...
    async def download(self, zip_url: str, dest_dir: Path) -> None: ...   # 下载+解包+校验（R1/R2）
```

- M1 仅实现 `MinerUProvider`（httpx.AsyncClient）；`batch_id` 等 MinerU 概念封装在其内部，上层只见 `provider_task_id` 字符串（T-5 列仅为持久化该标识）。
- 本地部署切换路径：`LocalMinerUProvider.submit` 提交本地任务后 `poll` 立即/短轮询返回，`download` 退化为目录复制——Protocol 三方法均不需要改动上层编排。被否：在 service 层直接写 MinerU HTTP 调用（D10 明确预留切换，抽象是硬需求）；同步接口双轨（全 asyncio 与 FastAPI 对齐）。
- 错误分类（§10.4 表）由 MinerUProvider 内部的 code→异常映射产生，经编排层转为统一错误码。

## 11. 检索工具与智能体装配（双通道，D27）

> 2026-12-28 用户决策（混合方案）：写作智能体的主动检索走 **AgentScope 自带文件工具**（Grep/Read/Glob，直查 markdown 全文）；**参数候选提取（D12）保留分块 + FTS5 ranked 检索**保证确定性与结构化溯源。已修订 D9，见 decisions.md D27。

### 11.1 通道一：写作 / 评审智能体 — 自带文件工具（agentic 检索）

- **装配**：每项目一个 `Toolkit`，挂 2.0.13 内置的 `Grep` / `Read` / `Glob`，`LocalBackend(workdir=…)` 绑定项目文件目录（作用域同现设计的闭包绑定，模型天然只见本项目文件）：

  ```python
  from agentscope.tool import Toolkit, Grep, Read, Glob, LocalBackend

  async def build_project_toolkit(project_files_dir: Path) -> Toolkit:
      backend = LocalBackend(workdir=str(project_files_dir))
      tk = Toolkit()
      await tk.add_tool([Grep(backend=backend), Read(backend=backend), Glob(backend=backend)])
      return tk
  ```

- **依赖**：`pyproject.toml` 改为 `agentscope[tools]~=2.0.13`——`tools` extra 带入 ripgrep wheel（`ripgrep>=14.1,<15`，约 2MB，含 Windows 二进制）。**本机已实测**：中文两字词「带宽」直接命中（rg 子串匹配无 trigram 的 3 字符限制）、正则多词命中、content 模式带行号与上下文行。
- **行为特征**：检索即 rg 全文正则/子串匹配，**无排序、无 top-k 打分**；靠模型自主多轮检索（换词重查、Read 读上下文）弥补——agentic 检索与写作场景自然契合。`head_limit` 默认 250 行控制上下文预算。
- **图片感知（D25）**：解析产物 md 中图片引用内联（`![…](images/…)`），Grep/Read 输出天然可见——写作智能体直接感知资料图片，无需图片元数据旁路。
- **作用域说明**：`LocalBackend` 对模型传入的绝对路径不做强制重定向（源码核实）；越界防护依赖单用户本地假设（D26）+ M2 提示词约定使用相对路径。v2 若多用户部署，加工具中间件限制路径。
- 被否：①自研 `search_project_files` FunctionTool 供写作用（2.0.13 已内置成熟文件工具，重复造轮子）；②同时挂 Bash/PowerShell 工具（Grep/Read/Glob 已覆盖检索需求，缩小模型误用面）；③写作也走通道二 ranked 检索（模型自主检索不需要全局排序，免分块粒度调优负担）。

### 11.2 通道二：参数候选提取（M2）— FTS5 ranked 检索

- **入口**：`service.search`（§9）+ REST `POST /search`（§5.3，M1 验收与调试入口）。
- **M2 装配**：参数提取智能体挂自研薄工具（实现复用 `service.search`，M1 交付函数本体）：

  ```python
  def search_ranked(query: str, category: str = "", top_k: int = 5) -> list[dict]:
      """FTS5 ranked 检索，返回 [{citation, text, score, images}]（§5.3 同构）。"""
  ```

  返回的 citation 即 D12 参数「来源出处」的直接来源。
- 被否：①参数提取也走 agentic Grep（用户裁决保留 ranked 通道：流水线批量作业需要确定性 ranked 结果与结构化出处，模型自主探索的方差不可接受）；②M1 就把 `search_ranked` 挂进写作工具集（写作智能体用不到，双工具并存造成语义混淆——M2 参数提取智能体单独装配）。

### 11.3 双通道一致性

- **同源**：两通道读同一批解析产物（md 文件 + chunks/FTS 索引），无数据分叉。
- **图片**：通道一经 md 引用行感知；通道二经 `images.chunk_id` 随命中返回——各自贴合消费方式。
- **验收**：两通道在 M1 各有验收路径（§13）。

## 12. 配置项汇总（`.env` / pydantic-settings）

| 变量 | 必填 | 默认 | 说明 |
|------|------|------|------|
| `MINERU_API_TOKEN` | 解析必填 | — | MinerU 精准解析 Token（缺失→文件 failed(parse_unavailable)） |
| `DASHSCOPE_API_KEY` | M2 起 | — | 本 milestone 不消费，config 预留 |
| `SOLUTION_WRITER_DATA_DIR` | 否 | `./data` | 数据根目录（库、上传、产物） |
| `SOLUTION_WRITER_MINERU_BASE_URL` | 否 | `https://mineru.net/api/v4` | 测试替身/代理预留 |
| `SOLUTION_WRITER_MAX_POLL_SECONDS` | 否 | `1800` | 单文件轮询上限（§10.4 场景②） |
| `SOLUTION_WRITER_FTS_TOKENIZER` | 否 | `trigram` | `trigram` / `jieba`（§9.3） |

命名前缀区分部署敏感项（token）与应用配置；`MINERU_*` 对齐官方 SDK 约定便于用户认知。

## 13. M1 验收标准映射（对照 roadmap）

| roadmap M1 验收 | 本设计支撑 |
|-----------------|------------|
| 上传 PDF/Word → 自动解析 | §5.3 files 端点（202 + 状态机 §10.3） |
| 检索工具能命中内容 | 通道一：Toolkit 装配 Grep 实测命中 md（§11.1）；通道二：`POST /search` ranked 命中（§5.3）+ §9.4 量化验证 |
| 图片引用与文件可定位 | §8.2 图片-切块关联、§7 images 表、§5.3 images 端点 |
| 全程 API 可验证、无需前端 | §5 全部端点 + §6 SSE（curl 即可消费） |

实现切分建议（纵向切片，每步可验证）：①迁移 + repository + 项目/文件 CRUD（先在**文件库**上跑迁移冒烟，覆盖 WAL/事务交互；`pyproject.toml` 加 `agentscope[tools]` extra）→ ②MinerUProvider + 解析编排（先通 happy path）→ ③切块 + FTS 入库 + ranked search 端点（queries.json 与评测脚本骨架同步落地，先验证 §9.4 指标可计算）→ ④Toolkit 文件工具装配与 Grep 命中验收（§11.1）→ ⑤SSE 事件流 → ⑥兜底场景 + 启动对账 → ⑦检索评测跑达标线。

## 14. 裁决记录（已确认，2026-12-28）

| # | 事项 | 确认裁决 | 决策条目 |
|---|------|----------|----------|
| 1 | 「需求」实体（疑点 1） | 「需求」不是独立实体；项目 = 写作目标（名称）+ 项目资料集（§3.1） | D24 |
| 2 | 图片来源边界（疑点 2） | 资料图片可用于正文，模型按检索上下文判断与模板图片的替换关系；用户可在生成后上传替换任意正文图片（§3.2） | D25 |
| 3 | 并发与单用户假设（疑点 4） | 单用户本地无鉴权；项目级任务互斥，不同项目并行（§3.3） | D26 |

三条裁决已增补进 `docs/decisions.md`。M1 动工无前置设计决策。
