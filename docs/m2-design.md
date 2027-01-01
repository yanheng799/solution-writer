# M2 详细设计：写作主流程

> 状态：**已确认**（2026-12-31 经 grilling 逐项裁决，已增补 [decisions.md](decisions.md) D28–D35；其余为实现级设计决策，随本文档生效）。
> 依据：[decisions.md](decisions.md) D1–D27 · [workflow.md](workflow.md) 阶段 1–3 · [roadmap.md](roadmap.md) M2 与待定清单。
> 覆盖 roadmap 待定 **#4（三角色提示词与每章上下文构成）**、**#5（经验条目提炼时机与去重合并）**、**#2 的 M2 部分（表结构）**、**#9 的智能体层测试策略**。
> 关联：[m1-design.md](m1-design.md)（citation 构造、检索双通道、SSE 总线、repository 隔离等约定直接复用，本文不重复解释）。
> 约束：本文件不修改 M1 已实现代码与 `000_init.sql`；新增结构全部落在 `001_m2.sql`。DDL 已在本机 SQLite 3.50.4 文件库逐字执行验证（ALTER/CHECK/UNIQUE/级联/FTS 触发器/integrity-check）。
>
> **审查修订（2026-12-31，opus 架构审查后落地）**：C1 门禁矛盾按用户裁决「扩门禁」修正（§5.1/§6.2/§9.5 对齐——completed 阶段允许编辑/再确认大纲与章节重生成，受理后 stage 回落 writing）；I1 衔接签名以 PR #19 重构后为准（`ctx: AppContext` 风格，model_factory 落 AppContext 字段）；I2 切片顺序修正；I3 locate_chunk 路径基准统一为 workdir；I4 补 `chapter.confirmed`/`chapter.rechecked` 事件；I5 参数状态机补三条迁移；I6 正文图片引用规范；I7 `target_chars` 配置化；Minor 择要（错误码附注/outline_busy/原子口径/分词措辞/标注表位置/静默删章言明等）随文修订。

## 1. 范围与非目标

## 1. 范围与非目标

**范围内**：参数清单（候选抽取 → 确认状态机 → 变更联动）、大纲（Markdown 唯一真相 + 确认解析为章节）、逐章写作流水线（上下文组装 + 评审 + 自动重写 + 自动续写 + 章节摘要）、章节确认与参数 `stale` 联动、经验条目库（提炼 / 去重合并 / 召回注入 / global 限流）、项目阶段状态机、写作并发与重启恢复、SSE 事件扩展、`001_m2.sql` 全部表、`scripts/eval_params.py` 评测骨架。

**非目标**（M3 或更后）：前端与交互、docx 导出、图片点击替换、embedding / 向量检索、多层递归摘要（rollup 只做一层压缩）、章节并行生成、经验条目的手工编辑 API、全局经验库管理界面、真实模型的质量回归测试（改为离线评测脚本）。

## 2. 术语

| 术语 | 含义 |
|------|------|
| 参数项（param item） | 方案中的核心数据：名称 + 值 + 单位 + 来源出处（D12），落 `param_items` |
| 规范名（canonical_name） | 参数的归一化名称，分组键之一；由模型按提示词规范产出 |
| 冲突组（conflict group） | 同 `(规范名, 单位)` 下出现多个不同值的集合；组分派生出，不落列 |
| 表格要点（kind=table） | 同构表格（>10 行）不逐行抽参，改抽「列名 + 取值域 + 引用块」的一条参数项 |
| 大纲（outline） | Markdown 文本，章节结构的唯一真相，落 `outlines` |
| 章节（chapter） | 大纲确认后解析出的结构化章节，落 `chapters`，带正文与状态 |
| 章节摘要（summary） | ≤300 字结构化摘要（结论 / 决策 / 参数 / 对后续约束），供后章写作使用 |
| rollup | 前序章节摘要超预算时经模型压缩后的缓存文本，落 `chapter_rollups` |
| 评审轮次（round） | 一次评审调用及其后是否重写；round 0 起，最多 round 2 |
| 经验条目（experience） | 可复用的写作/评审规律，含类别、来源、范围、采纳次数（D13） |
| 写作运行（writing_run） | 一次流水线执行记录（参数抽取 / 大纲 / 章节 / 经验提炼），落 `writing_runs` |
| 项目阶段（stage） | `projects.stage`：`materials → params_pending → outline_pending → writing → completed` |
| 参数检索模式 | `SOLUTION_WRITER_PARAM_RETRIEVAL`：`ranked` / `agentic` / `both`（§9.1） |

## 3. 裁决总表（12 项，2026-12-31）

| # | 事项 | 裁决摘要 | 详述 | 决策条目 |
|---|------|----------|------|----------|
| A1 | 参数检索通道 | 双工具可配置 `ranked`(默认)/`agentic`/`both`；agentic 必须配确定性 `locate_chunk(file, line)`，A/B 用 `scripts/eval_params.py` | §9.1/§9.2/§9.6 | D28 |
| A2 | 参数粒度 | 分组键 `(规范名, 单位)`；同值合并记 `occurrences`；同名不同值全保留为冲突组且不占 60 条截断额度；同构表格 >10 行只抽列名+取值域+引用块；清单按名称字典序、同名相邻 | §9.3 | D29 |
| A3 | 参数确认 | 不允许残留 candidate；一键全采纳；rejected 保留并抑制后续同名同值；用户新增项 `modified`+`source=user`；0 参数需显式确认；写作只注入 confirmed/modified | §9.4 | D29 |
| A4 | 大纲真相 | Markdown 唯一真相 `outlines(content_md,status,version)`；`#`–`####` 成层级、`#####` 并入当前章；确认时解析为 `chapters`；再确认：同名同序保留正文、新增 pending、删除已 confirmed 章 409 `outline_conflict` | §10 | D30 |
| A5 | 章节摘要 | 独立轻量调用，评审修订后、进入 `awaiting_confirm` 前生成；≤300 字结构化；存 `summary` + `summary_source_hash`；用户编辑后 hash 变则重算，失败不阻断（派生 `summary_stale`） | §11.3 | D30 |
| A6 | 上下文预算 | 输入约 12k：系统+大纲目录 1.5k、本章 0.3k、参数 ≤20 条 1.5k、前序摘要 3.6k、经验 0.6k、工具结果 ~4.5k；**不含上一章结尾原文**；参数按 title+note 子串命中优先、不足 8 条补最高频；rejected 永不注入；检索证据不预注入 | §11.2 | D31 |
| A7 | 摘要压缩 | 超预算调模型二次压缩（非硬截断）；`chapter_rollups` 缓存；某章摘要重算 → 删除 `upto ≥ 该章` 的 rollup；压缩仍超则硬截断+日志 | §11.4 | D31 |
| A8 | 评审与失败 | 每版正文评审 1 次、自动重写 ≤2 次；仍有 issues 照常交付 `awaiting_confirm` 并展示；模型异常 `failed(model_error,retryable)`；`finished_reason=length` 自动续写 ≤2 次，仍截断 `truncated=true`；生成中重复请求 409 `chapter_busy`；confirmed 章 generate 409 `chapter_confirmed`；评审落 `chapter_reviews(round,issues_json,revised_md,applied)` | §11.5/§11.6 | D32 |
| A9 | 经验库 | 每章确认后 ≤1 次提炼，按动作分流；`category ∈ {preference,structure,review,param}`、content ≤120 字、`source ∈ {edit,rewrite,review,template,exemplar}`、`scope ∈ {project,global}`、`adopt_count`；归一化去重 +1、关键词重合 ≥70% 且字数差 ≤30% 时每章最多 1 次模型批量合并；召回写作 preference/structure top-5、评审 review top-5、注入 ≤600 字；global 限流启用；模板风格锚点在大纲确认后一次性提炼 ≤5 条 | §12 | D33 |
| A10 | 参数变更联动 | 只标「confirmed 且正文含参数名或旧值」的章节；`confirmed→stale` + `stale_reasons` JSON；解除走 regenerate 或 `POST …/recheck`；提供批量「全部标为已复核」；`params_pending` 阶段改参数不联动 | §9.5 | D34 |
| A11 | 并发与恢复 | 解析与写作共用同一把项目锁 `get_project_lock`；同项目写作串行、跨项目并行；重启后非终态 `writing_runs` → `failed(interrupted,retryable)`，章节部分正文落库 + `failed(interrupted)` + `truncated`，不自动重跑 | §5.5 | D35 |
| A12 | M2 范围与模型 | 上表 + SSE 扩展 + 重启恢复 + `scripts/eval_params.py`；不含前端/docx/图片替换/embedding/多层递归摘要；默认 `qwen-plus`（可切 `qwen-max`），温度：写作 0.6、评审 0.2、摘要与经验 0.2 | §14/§15 | D28–D35 |

## 4. 总体模块结构

```
src/solution_writer/
├── migrations/001_m2.sql           # §8 全部 DDL（含 projects.stage）
├── repositories/
│   ├── params.py      # param_items 全部 SQL（含冲突组聚合、抑制查询）
│   ├── outlines.py    # outlines 单行读写
│   ├── chapters.py    # chapters + chapter_reviews + chapter_rollups
│   ├── experiences.py # experiences + experiences_fts（含召回查询）
│   ├── runs.py        # writing_runs
│   └── projects.py    # 增：stage 读写与门禁辅助
├── services/
│   ├── params.py      # 抽取编排、归一/分组/截断、确认、变更联动（stale）
│   ├── outline.py     # 大纲生成、Markdown 解析、确认落 chapters
│   ├── writing.py     # 逐章流水线：写作 → 评审 → 重写 → 续写 → 摘要
│   ├── context.py     # 上下文预算组装 + 参数筛选 + 经验注入
│   ├── summary.py     # 章节摘要生成/重算 + rollup 压缩与失效
│   ├── experiences.py # 提炼分流、去重合并、召回限流
│   ├── retrieval_tools.py # 参数检索双通道装配（ranked / agentic + locate_chunk）
│   └── document.py    # 已确认章节汇总为 Markdown
├── agents/
│   ├── models.py      # 模型工厂（DashScope，测试可注入假模型）
│   ├── prompts.py     # §13 提示词模板
│   └── assembly.py    # AgentScope Agent / Toolkit 装配
└── api/
    ├── params.py  ├── outline.py  ├── chapters.py  ├── experiences.py  └── document.py
scripts/eval_params.py             # §9.6 参数抽取 A/B 评测骨架
```

后台协程沿用 M1 方式：`asyncio.create_task` + `get_project_lock`，不引入任务队列（D26 单用户单进程假设不变）。

## 5. 状态机与并发（A11）

### 5.1 项目阶段

`projects.stage`（`001_m2.sql` 新增列，默认 `materials`）：

| 前阶段 | 事件 | 后阶段 |
|--------|------|--------|
| materials | 参数抽取成功（`POST /params/extract` 的 run 结束且无致命错误） | params_pending |
| params_pending | `POST /params/confirm` 成功 | outline_pending |
| outline_pending | `POST /outline/confirm` 成功 | writing |
| writing | 全部章节 `status=confirmed` | completed |
| completed | 大纲再次确认新增章节（新增章 `pending`） | writing |
| completed | 任一章 `POST …/generate` 受理（含 stale 章重写） | writing（审查修订 C1：completed 门禁放开，§6.2 同步） |
| completed | 参数变更导致某章 `stale` | completed（阶段不变；`document` 端点因存在非 confirmed 章而 409） |

阶段是**门禁**而非真相：端点允许的 stage 见 §6.3 各端点；越级调用返回 409 `project_stage_invalid`，message 给出当前阶段。每次阶段迁移推 `project.stage` SSE 事件。

### 5.2 参数项状态

| 前状态 | 事件 | 后状态 |
|--------|------|--------|
| candidate | `PATCH` 置 confirmed / 一键全采纳 | confirmed |
| candidate | `PATCH` 改值 | modified |
| candidate | `PATCH` 置 rejected | rejected |
| confirmed / modified | `PATCH` 改值或改单位 | modified（`original_value` 保留首次抽取值） |
| rejected | `PATCH` 置 confirmed（用户反悔） | confirmed |
| modified | `PATCH` 置 confirmed（用户接受改值） | confirmed（审查修订 I5） |
| confirmed / modified | `PATCH` 置 rejected（接受后反悔剔除） | rejected（审查修订 I5） |
| confirmed / modified / rejected | `PATCH` 仅改 `canonical_name` 或 `note` | 状态不变（审查修订 I5） |

- 无 `candidate` 之外的自动迁移；`confirm` 端点要求无 `candidate` 残留（A3）。
- `confirmed` / `modified` 是写作注入的唯一来源。

### 5.3 章节状态

| 前状态 | 事件 | 后状态 |
|--------|------|--------|
| pending | `POST …/generate` 受理 | writing |
| writing | 流水线完成（含评审/重写/摘要） | awaiting_confirm |
| writing | 模型异常 / 上下文溢出 / 进程重启 | failed（`error_code` 见 §5.6） |
| awaiting_confirm | `POST …/confirm` | confirmed |
| awaiting_confirm | `POST …/generate`（用户不想采纳当前稿，重生成） | writing |
| failed | `POST …/generate` | writing |
| confirmed | 参数变更命中该章正文 | stale（`stale_reasons_json` 追加） |
| stale | `POST …/recheck`（用户复核） | confirmed |
| stale | `POST …/generate`（重写正文） | writing |
| stale | `POST …/confirm`（带编辑正文的确认） | confirmed |
| confirmed | `POST …/confirm`（编辑已确认章正文） | confirmed（保留，重算摘要、触发提炼） |

- `writing` 是**派生性短状态**：有在途协程才有该状态，进程重启后按 §5.5 置 failed。

### 5.4 大纲状态

`outlines.status ∈ {draft, confirmed}`；`version` 每次生成或确认 +1（用于 SSE 与前端判断"新稿"）。用户 `PUT` 编辑后 `status=draft`（未确认的 Markdown 不驱动章节）。

### 5.5 并发与重启恢复

- **同一把项目锁**：解析（M1 `services/ingest.py`）与写作（参数抽取、大纲生成、章节生成）共用同一把项目锁。**衔接签名以 PR #19 重构后为准**：`get_project_lock(ctx: AppContext, project_id)`（`ctx.project_locks`），后台协程/端点统一收 `ctx: AppContext`；M2 新增的 `model_factory` 落 `AppContext` 新字段（与 db/settings/parser_provider_factory 同型，见 `app_context.py`）。同项目内所有重任务串行；跨项目并行（D26）。
- **拒绝而非排队**（写作与解析的差异，设计决策）：写作类端点进入前先查本项目在途 `writing_runs(status=running)` 或 `lock.locked()`，命中即 409（`chapter_busy` / `params_busy` / `outline_busy`），不排队。**实现口径（审查修订）**：预检与获取之间不得有 await 点（单线程事件循环内顺序执行即原子）；获取失败即 409，绝不退化为排队。理由：写作单次分钟级，排队会叠加超时并使"谁在等"不可见；解析侧（M1）保持排队语义不变。
- **跨类互斥**：解析在途时发写作 → 409 `project_busy`（message 说明"资料解析中"）；写作在途时上传文件 → 走 M1 既有排队逻辑（等锁），不新增约束。
- **重启恢复**（`lifespan` 内，先写作后解析；M1 解析对账逻辑不变）：
  1. `writing_runs.status='running'` → `failed`，`error_code=interrupted`，`error_message="服务重启中断"`；
  2. `chapters.status='writing'` → `failed`，`error_code=interrupted`；已落库的部分正文保留，`truncated=1`；
  3. 不自动重跑（与 M1 `pending` 文件不同：写作无外部可恢复的任务标识，重跑会产生费用与不确定内容）；用户经 `POST …/generate` 重试。
- `writing_runs` 只作运行审计与在途判定，不驱动状态机。

### 5.6 错误码（M2 新增，格式沿用 `{"error":{"code","message"}}`）

| HTTP | code | 场景 |
|------|------|------|
| 404 | `param_not_found` / `outline_not_found` / `chapter_not_found` | 路径资源不存在 |
| 409 | `project_stage_invalid` | 端点与 `projects.stage` 不匹配（§5.1 门禁） |
| 409 | `params_pending_items` | 确认时仍有 `candidate`（message 含未决数） |
| 409 | `params_empty` | 0 条可注入参数且未显式 `ack_empty` |
| 409 | `params_busy` | 同项目参数抽取在途 |
| 409 | `outline_busy` | 大纲生成在途（审查修订 Minor-2） |
| 409 | `outline_conflict` | 再确认删除或重排已 `confirmed` 章 |
| 409 | `chapter_busy` | 同项目写作在途 |
| 409 | `chapter_confirmed` | 对 `confirmed` 章调用 `generate` |
| 409 | `chapter_out_of_order` | 前序章未 `confirmed` 时生成后续章 |
| 409 | `chapters_not_confirmed` | 汇总导出时存在非 `confirmed` 章 |
| 422 | `outline_empty` / `outline_parse_failed` | 大纲为空 / 无任何 `#` 标题可解析 |
| 500 | `internal_error` | 未预期异常 |

复用 M1 码（审查修订 Minor-1）：`project_busy`（解析与写作跨类互斥，§5.5）、`validation_error`（422，含 PATCH UNIQUE 冲突）；503 `model_unavailable`（DashScope key 缺失，§15）。

章节 `failed` 的 `error_code`（非 HTTP，落 `chapters.error_code`）：`model_error`（retryable）、`context_overflow`（重试无效，需人工缩章）、`interrupted`（retryable）。

## 6. API 资源形状

### 6.1 设计决策

- **决策**：沿用两级路径 `/api/projects/{pid}/...`；写作类长任务一律 `202 + {run_id}` 受理，进度与结果经 SSE 与 REST 查询；同步端点只做状态迁移与清单读写。
- **理由**：与 M1 文件解析的交互模型一致（202 + 状态查询 + SSE），前端只需一套模式。
- **被否**：①同步阻塞返回生成结果（分钟级请求，超时与重试都不友好）；②独立 `/api/tasks` 通用任务资源（`writing_runs` 已按项目归属，独立资源只增加一层映射）。

### 6.2 端点总览

| 方法 | 路径 | 语义 | 成功码 | 允许 stage |
|------|------|------|--------|------------|
| POST | `/api/projects/{pid}/params/extract` | 触发参数候选抽取（异步 run） | 202 | materials, params_pending |
| GET | `/api/projects/{pid}/params` | 参数清单（含冲突组与计数） | 200 | 全部 |
| POST | `/api/projects/{pid}/params` | 用户新增参数项（`modified`/`source=user`） | 201 | params_pending, writing, completed |
| PATCH | `/api/projects/{pid}/params/{item_id}` | 改状态 / 值 / 单位 / 名称 / 备注 | 200 | params_pending, writing, completed |
| POST | `/api/projects/{pid}/params/accept-all` | 一键全部采纳（`candidate→confirmed`） | 200 | params_pending |
| POST | `/api/projects/{pid}/params/confirm` | 参数清单确认（进入 outline_pending） | 200 | params_pending |
| POST | `/api/projects/{pid}/outline/generate` | 大纲生成（异步 run） | 202 | outline_pending |
| GET | `/api/projects/{pid}/outline` | 当前大纲（Markdown + 状态 + 版本） | 200 | 全部 |
| PUT | `/api/projects/{pid}/outline` | 用户编辑大纲 Markdown | 200 | outline_pending, writing, completed |
| POST | `/api/projects/{pid}/outline/confirm` | 解析并确认大纲 → 章节 | 200 | outline_pending, writing, completed |
| GET | `/api/projects/{pid}/chapters` | 章节列表（不含正文） | 200 | 全部 |
| GET | `/api/projects/{pid}/chapters/{cid}` | 章节详情（含正文、评审历史、摘要） | 200 | 全部 |
| POST | `/api/projects/{pid}/chapters/{cid}/generate` | 生成/重生成该章（异步 run） | 202 | writing, completed |
| POST | `/api/projects/{pid}/chapters/{cid}/confirm` | 确认章节（可直接带编辑后正文） | 200 | writing, completed |
| POST | `/api/projects/{pid}/chapters/{cid}/recheck` | `stale → confirmed`（已复核） | 200 | writing, completed |
| POST | `/api/projects/{pid}/chapters/recheck-all` | 批量置为已复核 | 200 | writing, completed |
| GET | `/api/projects/{pid}/document` | 已确认章节汇总 Markdown | 200 | writing, completed |
| GET | `/api/projects/{pid}/experiences` | 经验条目（项目级 + 权威召回视角） | 200 | 全部 |
| GET | `/api/experiences` | 全局经验条目查询（`scope=global`） | 200 | — |

### 6.3 端点明细

#### 参数

```http
POST /api/projects/{pid}/params/extract
→ 202 {"run_id": "<uuid4hex>", "kind": "params_extract", "status": "running"}
```

- 幂等语义：已有在途抽取 → 409 `params_busy`。
- 重抽取（`materials`/`params_pending` 均可）：先删本项目全部 `status='candidate'` 行，再写入新候选；`confirmed`/`modified`/`rejected` 行保留，且新候选与既有 `(规范名, 单位, 值)` 相同则跳过（含 `rejected` 抑制，§9.4）。
- 失败（模型异常）→ run `failed`，阶段保持 `materials` 不变，SSE `params.extract.failed`；用户可重试。

```http
GET /api/projects/{pid}/params
→ 200 {"stage": "params_pending",
       "counts": {"candidate": 3, "confirmed": 18, "modified": 2, "rejected": 1},
       "conflict_group_count": 1,
       "truncated": 0,
       "items": [{"id": "…", "kind": "item", "canonical_name": "工期", "unit": "天",
                  "value": "90", "original_value": null, "occurrences": 3,
                  "status": "confirmed", "source": "extracted",
                  "citations": [{"citation": "[来源: 项目资料/需求书.pdf > 4.2 工期 > #12]",
                                  "source_file_id": "…", "heading_path": "4.2 工期",
                                  "chunk_index": 12, "page_numbers": "8"}],
                  "conflict_group": "工期",
                  "note": "", "created_at": "…", "updated_at": "…"}]}
```

- 排序：`canonical_name` 升序（SQLite UTF-8 二进制序，非拼音）、再 `unit`、再 `value` —— 保证同名相邻（A2）。
- `conflict_group` 非 `null` 表示该 `(规范名, 单位)` 下存在多个取值（服务端聚合派生，不落列，§9.3）。
- `truncated` 为本次抽取被截断丢弃的候选数（§9.3）。

```http
POST /api/projects/{pid}/params
{"canonical_name": "蓄电池后备时长", "value": "2", "unit": "小时", "note": "资料未提及，按客户要求"}
→ 201 {<item>}      # status=modified, source=user, citations=[]
```

```http
PATCH /api/projects/{pid}/params/{item_id}
{"status": "confirmed"}                 # 或 {"value": "120", "unit": "天", "note": "…"}
→ 200 {<item>}
```

- 允许字段：`status` / `value` / `unit` / `canonical_name` / `note`；改 `(规范名,单位,值)` 与既有行冲突 → 409 `params_pending_items` 之外的新错误并入 422 `validation_error`（UNIQUE 冲突转业务错误，message 指出冲突项）。
- 值或名称变化触发 §9.5 的章节 `stale` 联动（仅当阶段为 `writing`/`completed` 且该项此前为 `confirmed`/`modified`）。

```http
POST /api/projects/{pid}/params/accept-all
→ 200 {"confirmed": 3}
```

```http
POST /api/projects/{pid}/params/confirm
{"ack_empty": false}
→ 200 {"stage": "outline_pending", "confirmed": 21}
```

- 仍有 `candidate` → 409 `params_pending_items`（A3：不允许残留）。
- `confirmed + modified == 0` 且 `ack_empty != true` → 409 `params_empty`（0 参数必须显式确认）。
- 成功推 `project.stage`；此后参数变更走 §9.5 联动规则。

#### 大纲

```http
POST /api/projects/{pid}/outline/generate
→ 202 {"run_id": "…", "kind": "outline", "status": "running"}

GET /api/projects/{pid}/outline
→ 200 {"content_md": "# 项目概述\n…", "status": "draft", "version": 2, "updated_at": "…"}
# 尚无大纲 → 404 outline_not_found

PUT /api/projects/{pid}/outline
{"content_md": "# 项目概述\n要点…"}
→ 200 {"content_md": "…", "status": "draft", "version": 2, "updated_at": "…"}
# 用户编辑不增 version，只把 status 置回 draft

POST /api/projects/{pid}/outline/confirm
→ 200 {"version": 3, "chapters": [{"id": "…", "order_index": 1, "title": "项目概述",
                                    "level": 1, "status": "pending"}],
       "created": 9, "kept": 0, "deleted": 0}
```

- 解析与再确认规则见 §10.3；`outline_parse_failed`（422）表示 Markdown 中无任何 `#` 标题。
- 再确认时删除/重排已 `confirmed` 章 → 409 `outline_conflict`（message 列出冲突章节）。

#### 章节

```http
GET /api/projects/{pid}/chapters
→ 200 {"items": [{"id": "…", "order_index": 1, "title": "项目概述", "level": 1,
                  "status": "confirmed", "truncated": false,
                  "summary": "结论：…", "summary_stale": false,
                  "stale_reasons": [], "review_issue_count": 0,
                  "word_count": 1832, "updated_at": "…"}]}
```

- `summary_stale` 派生：`summary_source_hash != sha256(content_md)`（§11.3）。

```http
GET /api/projects/{pid}/chapters/{cid}
→ 200 {<列表字段>, "outline_note": "…", "content_md": "## 项目概述\n…",
       "error_code": null, "error_message": null,
       "reviews": [{"round": 0, "issues": [...], "applied": true, "created_at": "…"}]}
```

```http
POST /api/projects/{pid}/chapters/{cid}/generate
{"rewrite_instruction": null, "target_chars": null}  # 均可选；rewrite_instruction 非空即「意见重写」（截断 1000 字，落 run meta_json，§12.1）；target_chars 为该章大概字数（>0，落 chapters.target_chars，§13.3）
→ 202 {"run_id": "…", "kind": "chapter", "chapter_id": "…", "status": "running"}
```

- 门禁：`projects.stage='writing'`；章节 `status ∈ {pending, failed, awaiting_confirm, stale}`；`confirmed` → 409 `chapter_confirmed`；前序章未全部 `confirmed` → 409 `chapter_out_of_order`（D3 串行逐章）。
- `rewrite_instruction`（2027-01-01 补充裁决）：注入写作提示词作为用户重写意见；本章确认后按 §12.1「意见重写」分流提炼（`source=rewrite`）。
- 重新生成会删除该章既有 `chapter_reviews`，round 从 0 重新计。
- 正文流式内容经 SSE `chapter.delta` 推送，最终以 `chapter.awaiting_confirm` / `chapter.failed` 收尾。

```http
POST /api/projects/{pid}/chapters/{cid}/confirm
{"content_md": null}                  # null 表示采纳当前稿；传字符串表示直接编辑后的正文
→ 200 {"chapter": {<列表字段>}, "summary_regenerated": true, "experience_run_id": "…"}
```

- 允许 `status ∈ {awaiting_confirm, stale, confirmed}`（`confirmed` 章的再次确认 = 编辑后重确认）。
- 若 `content_md` 变化：重算摘要（§11.3，失败标记 `summary_stale` 不阻断）、重算 `stale_reasons`（编辑确认即视为已复核 → 清空）。
- 成功后异步启动经验提炼（≤1 次，§12.1），`experience_run_id` 可空（无修改无 issues 时不提炼）。
- 全部章节 `confirmed` → 阶段转 `completed`。

```http
POST /api/projects/{pid}/chapters/{cid}/recheck
→ 200 {"chapter": {<列表字段，status=confirmed，stale_reasons=[]>}}

POST /api/projects/{pid}/chapters/recheck-all
{"confirm": true}
→ 200 {"rechecked": 3}
```

- `recheck-all` 只处理 `status='stale'` 的章节；`confirm` 必须为 `true`（前端二次确认由 UI 承担，服务端要求显式布尔）。

#### 汇总与经验

```http
GET /api/projects/{pid}/document
→ 200 text/markdown; charset=utf-8      # 各章 content_md 按 order_index 拼接
# 存在非 confirmed 章 → 409 chapters_not_confirmed（message 列出 title 与状态）
```

- 汇总不加额外标题（章正文已含自身标题层级）；封面、页眉、目录等元信息属 M3 导出（§19）。

```http
GET /api/projects/{pid}/experiences
→ 200 {"items": [{"id": 12, "scope": "project", "category": "preference",
                  "content": "表格一律用 Markdown 表格并显式标注单位", "source": "edit",
                  "source_chapter_id": "…", "adopt_count": 2, "updated_at": "…"}]}

GET /api/experiences?scope=global&category=review&limit=20
→ 200 {"items": [...]}
```

- 只读端点（M2 不做经验编辑/删除；错误经验通过后续提炼的 `adopt_count` 与召回排序自然淘汰，§19）。

## 7. SSE 事件扩展

沿用 M1 §6 帧格式与投递语义（at-most-once、无回放、`heartbeat` 15s、事件仅作通知）。`connected` 载荷向后兼容扩展：保留 `snapshot`（文件数组），新增 `project` 键。

```json
event: connected
data: {"snapshot": [{"file_id": "…", "parse_status": "parsing"}],
       "project": {"stage": "writing",
                   "running": {"run_id": "…", "kind": "chapter", "chapter_id": "…"},
                   "counts": {"chapters_total": 9, "chapters_confirmed": 3}}}
```

| event | 触发时机 | payload |
|-------|----------|---------|
| `project.stage` | §5.1 阶段迁移 | `{"stage": "writing"}` |
| `params.extract.started` | 抽取 run 受理 | `{"run_id": "…"}` |
| `params.extract.progress` | 抽取过程（工具轮次或被采纳候选数变化） | `{"run_id": "…", "candidate_count": 12}` |
| `params.extract.completed` | 抽取成功入库 | `{"run_id": "…", "item_count": 24, "conflict_group_count": 1, "truncated": 0}` |
| `params.extract.failed` | 抽取失败 | `{"run_id": "…", "error_code": "model_error", "retryable": true}` |
| `params.updated` | 新增/修改/确认/一键采纳 | `{"item_id": "…", "status": "confirmed", "counts": {…}}` |
| `outline.started` / `outline.completed` / `outline.failed` | 大纲 run | `{"run_id": "…"}` / `{"run_id": "…", "version": 2, "chapter_count": 9}` / `{"run_id": "…", "error_code": "model_error"}` |
| `outline.confirmed` | 大纲确认落章节 | `{"version": 3, "created": 9, "kept": 2, "deleted": 0}` |
| `chapter.started` | 章节 run 开始 | `{"chapter_id": "…", "order_index": 4, "title": "系统架构"}` |
| `chapter.delta` | 正文流式增量（含续写） | `{"chapter_id": "…", "delta": "…"}` |
| `chapter.review` | 每轮评审完成 | `{"chapter_id": "…", "round": 0, "issue_count": 2}` |
| `chapter.awaiting_confirm` | 流水线收尾 | `{"chapter_id": "…", "order_index": 4, "issues": [...], "truncated": false, "summary_stale": false}` |
| `chapter.failed` | 章节失败 | `{"chapter_id": "…", "error_code": "model_error", "retryable": true}` |
| `chapter.stale` | 参数变更导致章节 stale | `{"chapter_id": "…", "reasons": [{"param_id": "…", "name": "工期", "old_value": "90", "new_value": "120"}]}` |
| `chapter.confirmed` | 章节确认（含编辑重确认，审查修订 I4） | `{"chapter_id": "…", "edited": false, "summary_regenerated": true}` |
| `chapter.rechecked` | stale 章复核（单章或批量，审查修订 I4） | `{"chapter_ids": ["…"], "batch": false}` |
| `experience.distilled` | 提炼完成 | `{"run_id": "…", "created": 2, "merged": 1, "scope": "project"}` |
| `heartbeat` | 每 15s（沿用） | `{}` |

## 8. SQLite 表结构（`001_m2.sql`）

### 8.1 设计决策

- **T-7**：M2 不动 M1 表结构，唯一例外是 `projects` 加 `stage` 列（`ALTER TABLE ADD COLUMN` 带默认值与 CHECK，已验证可在既有库上执行）。
- **T-8**：`experiences` 用 `INTEGER PRIMARY KEY`（其余表仍用 uuid4 hex）——与 `chunks` 同理，FTS5 外部内容表的 `content_rowid` 需要整数锚点；经验条目无跨系统 ID 需求。
- **T-9**：大纲每项目单行（`project_id` 主键），`version` 记录生成/确认次数；不做大纲版本历史表（chapters 已保留每章正文，历史回滚不是 M2 需求）。
- **T-10**：`conflict_group` 不落列——冲突组由 `(canonical_name, unit)` 分组聚合派生（`COUNT(DISTINCT value) > 1`），避免用户改值后需要同步维护冗余列。
- **T-11**：`chapter_reviews` 唯一约束 `(chapter_id, round)`；章节重生成时整体删除重建（round 语义从 0 重新计）。
- **T-12**：`chapter_rollups` 主键 `(project_id, upto_order_index)`，`upto_order_index` 语义为"覆盖第 1..upto 章（含）的压缩摘要"；写第 N 章取 `upto = N-1`，失效条件 `upto_order_index >= 被重算章的 order_index`（A7 原文口径）。

### 8.2 DDL（可执行）

> 交付于 `src/solution_writer/migrations/001_m2.sql`，由现有 `db.py::apply_migrations` 按文件名序应用（`user_version` 由 1 → 2）。文件内不写 PRAGMA；`ALTER TABLE` 与 `CREATE TABLE` 同一事务（已验证）。
> 增补：`002_chapter_target_chars.sql`（2027-01-01 裁决）——`chapters.target_chars INTEGER`（可空，CHECK >0），`user_version` 2 → 3；章节级用户目标字数，见 §13.3。

```sql
-- 001_m2.sql — M2 写作主流程表结构（docs/m2-design.md §8.2，已验证 DDL）

-- T-7：项目阶段（§5.1）
ALTER TABLE projects ADD COLUMN stage TEXT NOT NULL DEFAULT 'materials'
    CHECK (stage IN ('materials', 'params_pending', 'outline_pending', 'writing', 'completed'));

-- 参数清单（A2/A3/§9）
CREATE TABLE param_items (
    id             TEXT PRIMARY KEY,                -- uuid4 hex
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    canonical_name TEXT NOT NULL,                   -- 规范名（分组键 1）
    unit           TEXT NOT NULL DEFAULT '',        -- 单位（分组键 2）；无单位 ''
    value          TEXT NOT NULL,                   -- 当前值（用户修改即覆写）
    original_value TEXT,                            -- 抽取初值；仅被用户改过后非空（审计）
    kind           TEXT NOT NULL DEFAULT 'item'
                   CHECK (kind IN ('item', 'table')),   -- table：同构表格要点（§9.3）
    occurrences    INTEGER NOT NULL DEFAULT 1,      -- 同 (规范名,单位,值) 出现次数
    status         TEXT NOT NULL DEFAULT 'candidate'
                   CHECK (status IN ('candidate', 'confirmed', 'modified', 'rejected')),
    source         TEXT NOT NULL DEFAULT 'extracted'
                   CHECK (source IN ('extracted', 'user')),
    citations_json TEXT NOT NULL DEFAULT '[]',      -- §8.3 结构化 citation + 展示串，≤5 条
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (project_id, canonical_name, unit, value)
);
CREATE INDEX idx_param_items_project ON param_items(project_id, status);

-- 大纲：Markdown 唯一真相，每项目单行（A4/T-9）
CREATE TABLE outlines (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    content_md TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed')),
    version    INTEGER NOT NULL DEFAULT 1,          -- 生成/确认各 +1
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 章节（A4/A5/A8/A10）
CREATE TABLE chapters (
    id                  TEXT PRIMARY KEY,           -- uuid4 hex
    project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    order_index         INTEGER NOT NULL,           -- 1 起，与大纲解析顺序一致
    title               TEXT NOT NULL,
    level               INTEGER NOT NULL CHECK (level BETWEEN 1 AND 4),  -- # ~ ####
    outline_note        TEXT NOT NULL DEFAULT '',   -- 大纲中该章要点（写作上下文）
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'writing', 'awaiting_confirm',
                                          'confirmed', 'stale', 'failed')),
    content_md          TEXT NOT NULL DEFAULT '',
    summary             TEXT NOT NULL DEFAULT '',   -- ≤300 字结构化摘要（A5）
    summary_source_hash TEXT,                       -- sha256(content_md)；不等即 summary_stale
    review_issues_json  TEXT NOT NULL DEFAULT '[]', -- 最后一轮评审 issues（UI 展示）
    stale_reasons_json  TEXT NOT NULL DEFAULT '[]', -- A10：参数变更原因列表
    truncated           INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1)),
    error_code          TEXT,                       -- failed 时 model_error/context_overflow/interrupted
    error_message       TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE (project_id, order_index)
);
CREATE INDEX idx_chapters_project ON chapters(project_id, status);

-- 评审记录（A8/T-11）
CREATE TABLE chapter_reviews (
    id          TEXT PRIMARY KEY,
    chapter_id  TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    round       INTEGER NOT NULL,                   -- 0 起；每版正文只评审 1 次
    issues_json TEXT NOT NULL DEFAULT '[]',
    revised_md  TEXT NOT NULL DEFAULT '',           -- 该轮评审后的正文（最后一轮即待确认稿）
    applied     INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1)),  -- 该轮后是否触发重写
    created_at  TEXT NOT NULL,
    UNIQUE (chapter_id, round)
);

-- 前序摘要压缩缓存（A7/T-12）
CREATE TABLE chapter_rollups (
    project_id         TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    upto_order_index   INTEGER NOT NULL,            -- 覆盖第 1..upto 章（含）
    content            TEXT NOT NULL,
    source_chapter_ids TEXT NOT NULL DEFAULT '[]',  -- JSON 数组（失效排查用）
    created_at         TEXT NOT NULL,
    PRIMARY KEY (project_id, upto_order_index)
);

-- 写作运行记录（§5.5）
CREATE TABLE writing_runs (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    chapter_id    TEXT REFERENCES chapters(id) ON DELETE SET NULL,
    kind          TEXT NOT NULL
                  CHECK (kind IN ('params_extract', 'outline', 'chapter', 'experience')),
    status        TEXT NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    model         TEXT NOT NULL DEFAULT '',
    error_code    TEXT,
    error_message TEXT,
    meta_json     TEXT NOT NULL DEFAULT '{}',       -- 进度/计数（如 candidate_count）
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    updated_at    TEXT NOT NULL
);
CREATE INDEX idx_writing_runs_project ON writing_runs(project_id, started_at);
CREATE INDEX idx_writing_runs_status ON writing_runs(status);

-- 经验条目（A9/T-8）
CREATE TABLE experiences (
    id                INTEGER PRIMARY KEY,          -- FTS 外部内容锚点（同 chunks）
    project_id        TEXT REFERENCES projects(id) ON DELETE CASCADE,  -- global 为 NULL
    scope             TEXT NOT NULL CHECK (scope IN ('project', 'global')),
    category          TEXT NOT NULL
                      CHECK (category IN ('preference', 'structure', 'review', 'param')),
    content           TEXT NOT NULL,                -- ≤120 字
    source            TEXT NOT NULL
                      CHECK (source IN ('edit', 'rewrite', 'review', 'template', 'exemplar')),
    source_chapter_id TEXT REFERENCES chapters(id) ON DELETE SET NULL,
    adopt_count       INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    CHECK ((scope = 'project') = (project_id IS NOT NULL))
);
CREATE INDEX idx_experiences_project ON experiences(project_id, category);
CREATE INDEX idx_experiences_global ON experiences(scope, category);

CREATE VIRTUAL TABLE experiences_fts USING fts5(
    content,
    content = 'experiences',
    content_rowid = 'id',
    tokenize = 'trigram'
);

CREATE TRIGGER experiences_ai AFTER INSERT ON experiences BEGIN
    INSERT INTO experiences_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER experiences_ad AFTER DELETE ON experiences BEGIN
    INSERT INTO experiences_fts(experiences_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER experiences_au AFTER UPDATE ON experiences BEGIN
    INSERT INTO experiences_fts(experiences_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO experiences_fts(rowid, content) VALUES (new.id, new.content);
END;
```

验证项（本机 SQLite 3.50.4 文件库实际执行）：`user_version` 1→2；`stage` 默认值与 CHECK 生效；`param_items` 唯一键拒绝重复；`chapters(project_id, order_index)` 唯一；`chapter_reviews(chapter_id, round)` 唯一；`scope` 与 `project_id` 一致性 CHECK 生效；删章级联删评审、`writing_runs.chapter_id` 置 NULL；`experiences_fts` 三触发器增删改同步且 `integrity-check` 通过；删项目级联清空全部 M2 表（global 经验保留）。

## 9. 参数清单（A1 / A2 / A3 / A10）

### 9.1 检索双通道可配置（A1）

| 配置值 | 抽取智能体工具集 | 用途 |
|--------|------------------|------|
| `ranked`（默认） | `search_ranked(query, category, top_k)`（复用 `services/search.py::search_project`，返回 §5.3 hit 结构） | 确定性 ranked 检索，citation 直接来自命中 |
| `agentic` | `Grep` / `Read` / `Glob`（`toolkit_assembly.build_project_toolkit`）+ **`locate_chunk(file, line)`** | 需要上下文时直查 md；`locate_chunk` 保证引用可回落到 citation |
| `both` | 上述全部 | A/B 对照与过渡期使用 |

- 配置项 `SOLUTION_WRITER_PARAM_RETRIEVAL`，默认 `ranked`（D28 修订 D27 的"参数提取只走 ranked"为可配置，同时保留 ranked 为默认与验收基线）。
- **`locate_chunk(file, line)` 契约**（agentic 模式的确定性锚定，M2 必须实现）：

```python
def locate_chunk(file: str, line: int) -> dict:
    """file 为相对 LocalBackend workdir（data/projects/{pid}/files）的 md 路径
    （如 <fid>/parsed/full.md；审查修订 I3——与 §14 workdir 及 Grep/Glob 相对
    路径基准统一，不带 files/ 前缀），line 为 1 起行号。

    实现：读 md → 计算第 line 行首字符偏移 off → 查 source_file_id 对应 chunks 中
    char_start <= off < char_end 的块 → 返回 {citation, citation_fields, heading_path,
    chunk_index, text(截断 400 字), images}；未命中任何块时返回 {"error": "line_not_in_chunk"}。
    """
```

- 行号 → 字符偏移 → 反查 `chunks.char_start/char_end`，因此 agentic 检索得到的每一条引用都能退化为与 ranked 通道同构的 citation（D12 溯源不因通道而弱化）。
- 被否：agentic 模式不提供锚定工具、由模型自造引用串（引用无法校验，溯源失效，违背 D12）。

### 9.2 抽取输出契约与引用校验

模型每轮工具探索结束后输出严格 JSON：

```json
{"params": [{"kind": "item", "name": "核心交换机型号", "value": "S12700E-8", "unit": "",
             "citations": ["[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #5]"]},
            {"kind": "table", "name": "设备清单", "value": "列: 设备名称/型号/数量；取值域: 型号∈{S12700E-8, S5731}",
             "unit": "", "citations": ["[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #7]"]}]}
```

- **引用白名单校验**：服务端维护本次 run 中工具实际返回过的 citation 集合（ranked 命中串 / `locate_chunk` 产出串）；模型给出的 citation 不在白名单内即丢弃该条引用（参数本身保留，`note` 追加 `citation_unverified`）。`citations_json` 最多 5 条，去重后保留前 5。
- `name` 归一（服务端）：去首尾空白、合并连续空白、全角数字字母与括号转半角；`value` 保留原文写法（不做数值换算）。
- 被否：解析模型给的 `file:line` 自由文本作为引用（格式不稳，白名单校验无从建立）。

### 9.3 归一、合并、冲突与截断（A2）

- **分组键** `(canonical_name, unit)`；同一 `(键, value)` 完全相同 → 合并为一行，`occurrences += 1`，引用合并且最多留 5 条。
- **同名不同值** → 同一 `(规范名, 单位)` 下多行并存，全部标记为冲突组成员（`GET /params` 的 `conflict_group` 字段派生），**不占 60 条截断额度**；写作与评审都会看到这些值（§11.2），由用户在确认阶段裁决（裁决规则见 §9.4）。
- **截断**：非冲突项按「`occurrences` 降序、首次出现顺序」排序保留前 60 条（`SOLUTION_WRITER_PARAM_CANDIDATE_LIMIT`），超出部分不落库，丢弃数记入 run `meta_json.truncated` 与 `GET /params` 的 `truncated`。
- **同构表格特化**：模型识别到同一表头下重复记录 >10 行时，不逐行抽参，只产出 1 条 `kind='table'` 项（`canonical_name` 取表标题/章节名 + 列名集合，`value` 存列名与取值域摘要，引用指向该表格块）。判定阈值 10 行写进提示词（§13.1）；服务端不做表格结构解析（MinerU 输出已是 markdown 表格，逐行解析表格无参数语义，被否）。
- **清单返回顺序**：`canonical_name` 升序、`unit`、`value`（同名字段相邻，A2 字面要求）。

### 9.4 确认与抑制（A3）

- `POST /params/confirm` 前置：无 `candidate` 残留（否则 409 `params_pending_items`）；一键全采纳 `POST /params/accept-all` 可先批量置 `confirmed`。
- `rejected` 行**保留**，并在后续抽取时抑制「同名且同值」候选（查询既有 `rejected` 的 `(规范名, 单位, 值)` 集合，命中即跳过）；同名但不同值仍可作为冲突组成员出现。
- 用户新增项固定 `status='modified'`、`source='user'`、`citations_json='[]'`。
- 0 条可注入参数（`confirmed + modified == 0`）必须 `ack_empty=true` 才能确认（防止误把"抽取失败"当成"无参数"）。
- **写作注入只取 `confirmed` / `modified`**；`candidate` / `rejected` 永不进入上下文。
- 冲突组内的裁决方式（设计决策）：允许同组多行同时为 `confirmed`（用户可能确实需要并列多个方案），注入时按「同组多值 → 逐条列出并标注『资料存在多个取值，须按本章语境选用』」处理，评审提示词要求核对参数一致性。被否：确认阶段强制同组只留一条（会丢失可选方案信息，且模型/用户可能都无足够信息裁决）。

### 9.5 参数变更联动（A10）

触发条件（全部满足）：

1. `projects.stage ∈ {writing, completed}`；
2. 被 `PATCH` 的项在修改前 `status ∈ {confirmed, modified}`；
3. `value`、`unit` 或 `canonical_name` 发生变化（仅改 `note` 不触发）。

动作（单事务）：

1. 取该项目 `status='confirmed'` 且在本次变更**之前**尚未 stale 的章节；
2. 逐章判断 `content_md` 是否包含「参数名」或「旧值」（`str.contains`，忽略空白与大小写：正文去空白后包含去空白后的名/值即命中）；
3. 命中 → `status='stale'`，`stale_reasons_json` 追加 `{"param_id","name","old_value","new_value","detected_at"}`（同 `param_id` 已存在则不重复追加）；推 `chapter.stale`；
4. 未命中 → 不动（避免无谓的全章失效）。

- **解除**：`POST …/generate`（重写正文，成功后 `stale_reasons=[]`）或 `POST …/recheck`（用户人工复核，`stale→confirmed`，清空 reasons）；批量 `POST …/recheck-all`。
- **不联动**：`stage='params_pending'`（尚无写作上下文，章节不存在或全部 `pending`）；`candidate`/`rejected` 项的任何改动。
- `document` 端点因 `stale ≠ confirmed` 自动 409 `chapters_not_confirmed`，无需额外门禁。

### 9.6 A/B 评测（`scripts/eval_params.py`）

- **语料与标注**：同一批已入库语料；人工标注表 `scripts/params_eval.json`（**入库版本库**——审查修订 Minor-9：`test_data/` 已被 gitignore，标注表放该处不可复现）：

```json
{"project_id": "<pid>", "items": [{"name": "工期", "value": "90", "unit": "天"}, …]}
```

建议 ≥1 个项目、≥20 条参数（含 ≥3 条同名不同值的冲突样本、≥1 个同构表格）。
- **流程**：对同一项目分别以 `ranked` / `agentic`（可选 `both`）跑一次抽取（使用临时库副本，不污染生产库），按 `(归一化 name, 归一化 value)` 计算 precision / recall / F1；冲突样本单独统计"是否保留多值"。
- **输出**：控制台表格 + `test_data/params_eval_result.json`（含逐条漏抽/误抽明细、耗时、模型名）。
- **达标线**（建议，实测后回填）：recall ≥ 0.80、precision ≥ 0.70；若 `agentic` 全面不低于 `ranked` 则切换默认值（切换须改 D28 记录）。
- 骨架必须可运行：`uv run python scripts/eval_params.py --project <pid> --mode ranked,agentic`。

## 10. 大纲（A4）

### 10.1 Markdown 规则

- 层级：`#` → level 1，`##` → 2，`###` → 3，`####` → 4；`#####` 及更深**并入当前章**（不新增章节，文本追加到该章 `outline_note`）。
- 章节正文 = 该标题行下的非标题文本（即本章要点），合并为 `outline_note`（多段用换行连接，去首尾空白）；level 1 若无上级时作为"篇"级标题同样成为一个 `chapter`（不特殊处理层级语义）。
- 代码块（``` 围栏）内的 `#` 行不算标题（解析时跳过围栏区间）。
- 无任何标题行 → 422 `outline_parse_failed`；`content_md` 为空 → 422 `outline_empty`。

### 10.2 生成上下文

大纲智能体的输入（提示词见 §13.2）：项目名称（写作目标，D24）、模板的结构骨架（`category='template'` 文件的 md 按标题树抽取，最多 40 个标题 + 层级，无模板则空）、已确认参数摘要（名称 + 值 + 单位，最多 60 条纯文本）、结构类经验（`category='structure'` 项目级 + 全局召回，≤5 条）。不注入资料全文（大纲只需要结构与参数规模，正文证据由逐章写作时检索）。

### 10.3 确认与再确认（解析落章节）

确认在单事务内完成：

1. 解析 `content_md` → 有序章节列表 `[(title, level, note)]`（顺序即 `order_index`，从 1 起）；
2. 与现有 `chapters` 匹配：按「`title` + 该 `title` 在其出现序列中的第 k 次」匹配（支持大纲中重复标题）；
   - 匹配且 `title` 未变 → 保留 `content_md` / `status` / `summary` / `summary_source_hash` / `review_issues_json`，仅更新 `order_index`、`level`、`outline_note`；
   - 未匹配到现有章 → 新增 `status='pending'`；
   - 现有章在新大纲中不存在 → 若 `status='confirmed'` 或 `stale` → **409 `outline_conflict`**（整事务回滚，message 列出冲突章节）；否则删除（级联删 `chapter_reviews`，`experiences.source_chapter_id` 置 NULL）。**注意：`failed`/`awaiting_confirm` 章会被静默删除（审查修订 Minor-11）——已生成内容无提示丢弃，属有意取舍（未确认稿无保留价值）。**；
3. **唯一约束规避**：保留章的 `order_index` 重排时，先把该项目全部章节 `order_index` 统一偏移 `-1000`，再按新序赋值，避免 `UNIQUE (project_id, order_index)` 瞬时冲突（单事务内）；
4. 更新 `outlines.status='confirmed'`、`version += 1`；
5. 章节结构有任何增删或重排 → 删除该项目全部 `chapter_rollups`（前序摘要缓存失效）；
6. 阶段迁移：`outline_pending → writing`（`writing` 阶段追加章节则保持 `writing`，全部 confirmed 状态被打破时由 `completed` 回落到 `writing`）；
7. 推 `outline.confirmed` 与（必要时）`project.stage`。

- **再确认的结构约束**（设计决策）：`stage='writing'` 时只允许「末尾追加新章」；删除、重排、改标题已 `confirmed` 章一律 409 `outline_conflict`（前序摘要与既有正文的衔接假设被破坏，代价大于收益）。被否：`writing` 阶段允许任意重排（已确认章的前后文语义失效且无回滚机制）。

## 11. 逐章写作（A5 / A6 / A7 / A8）

### 11.1 流水线

```
POST /chapters/{cid}/generate
  └─ 锁 + 门禁（§6.3）→ writing_runs(kind=chapter, running) → chapter.status=writing
     1. 组装上下文（§11.2）                    → SSE chapter.started
     2. 写作调用（流式，温度 0.6）              → SSE chapter.delta 累积
        └─ finished_reason=length → 续写（≤2 次，§11.6）
     3. 评审 round=0（温度 0.2）                → chapter_reviews(round=0, applied=?)
        ├─ issues 非空且 rewrite_count<2 → 重写（温度 0.6）→ round=1 → …
        └─ issues 为空或已达上限 → 停止
     4. 生成章节摘要（温度 0.2，§11.3）          → chapters.summary + summary_source_hash
     5. 状态 → awaiting_confirm，run → succeeded  → SSE chapter.awaiting_confirm
```

- 每个 round 的 `revised_md` 存该轮定稿正文（最后一轮即 `chapters.content_md`）；`applied=1` 表示该轮之后执行了重写。
- 评审调用次数 ≤ 3（每版正文只评审 1 次），自动重写 ≤ 2 次（A8）。
- 任一步异常（模型错误/超时/JSON 解析失败）→ `chapter.status='failed'`、`error_code=model_error`、`retryable=true`；已产生的部分正文写回 `content_md` 供用户查看（不自动重试）。

### 11.2 上下文预算（A6）

装配逻辑在 `services/context.py`，按"片段 + 预算"逐块生成，token 估算用字符数近似（中文 1 字 ≈ 1 token，保守）：

| 片段 | 预算 | 生成规则 |
|------|------|----------|
| 系统提示词 + 全文大纲目录 | 1.5k | 提示词固定；目录 = 全部章节 `title`（含层级缩进），`outline_note` 每章截断至 60 字；仍超则只留 `title` |
| 本章 `title` + `outline_note` | 0.3k | `outline_note` 截断至 300 字 |
| 已确认参数（≤20 条） | 1.5k | 见下方筛选规则；每条一行「名称：值 单位」，`kind=table` 项最多 3 条 |
| 前序章节摘要 | 3.6k | 第 1..N-1 章摘要按序拼接；超预算 → §11.4 rollup |
| 经验注入 | 0.6k | 写作：`preference` + `structure` top-5；评审：`review` top-5（§12.4） |
| 工具检索结果（运行时） | ~4.5k | 不预注入；提示词约束单次 `Read` ≤200 行、`Grep` `head_limit=250` |
| **合计输入** | **≈12k** | `qwen-plus` 上下文 131k，预算按质量与成本设定，不是硬上限 |

**参数筛选规则**：候选 = 本项目 `confirmed`/`modified`；① 本章 `title` 或 `outline_note` 子串命中参数名或值 → 优先，最多 20 条；② 命中不足 8 条 → 按 `occurrences` 降序补足到 8 条（总数仍 ≤20）；③ `rejected`/`candidate` 永不注入；④ 冲突组多值逐条注入并加注「资料存在多个取值」。被否：全量注入（参数多时挤占摘要预算）、按 embedding 相似度检索（M2 明确不做向量）。

**不含"上一章结尾原文"**：章节衔接完全依赖前序摘要（A6 原文裁决）。理由：结尾原文对风格衔接的边际收益低于其预算占用，且易诱导模型重复上一章收尾话术。

**检索证据不预注入**：模型用 M1 通道一工具（`Grep`/`Read`/`Glob`）自主检索。注意 M1 实测偏离：`Read` 仅接受绝对路径，`Grep`/`Glob` 支持相对路径 —— 提示词必须区分（§13.3）。

### 11.3 章节摘要（A5）

- **时机**：评审与重写全部结束、写入 `chapters.content_md` 之后、状态置 `awaiting_confirm` 之前（独立轻量调用，温度 0.2，`max_tokens` 512）。
- **结构**：≤300 字，固定四段短标签：`结论` / `决策` / `参数`（本章引用的已确认参数名 + 数值原文）/ `约束`（对后续章节的约束点）。
- **落库**：`summary` + `summary_source_hash = sha256(content_md)`。
- **重算触发**：①`POST …/confirm` 携带的 `content_md` 与原值不同；②章节重新生成（流水线内自动覆盖）。重算失败不阻断确认：`summary` 保留旧值、`summary_source_hash` 不更新 → API 派生 `summary_stale=true`，SSE `chapter.awaiting_confirm.summary_stale=true`，并记 warning 日志。
- 被否：确认后异步补算摘要（下游章节可能先用到旧摘要，语义混乱）。

### 11.4 前序摘要预算与 rollup 压缩（A7）

1. 取第 1..N-1 章 `summary`（非空）按 `order_index` 拼接；`len ≤ 3600` 直接使用。
2. 超预算 → 查 `chapter_rollups(project_id, upto_order_index = N-1)`：
   - 命中 → 直接用缓存 `content`；
   - 未命中 → 调模型压缩（温度 0.2，提示词 §13.6：**只删减合并、不引入新事实、关键数值必须保留、保持章节顺序**）→ 结果写缓存（`source_chapter_ids` 记来源章 id）→ 使用。
3. 压缩后仍超 3600 → **硬截断**（保留距当前章最近的章节摘要，从最早章开始丢弃）+ 记 warning 日志（含丢弃章数）；不阻断生成。
4. **缓存失效**：某章摘要重算（重新生成或编辑后重算）→ `DELETE FROM chapter_rollups WHERE project_id=? AND upto_order_index >= <该章 order_index>`；大纲结构变化（增删/重排）→ 删除该项目全部 rollup。
5. 被否：直接硬截断（丢失早期关键约束，A7 明确要求先压缩）；多层递归摘要（M2 非目标）。

### 11.5 评审与重写（A8）

- **评审输入**：待评审正文、本章 `title`/`outline_note`、已确认参数块（同 §11.2 筛选结果）、评审类经验（`review` top-5）、前序摘要（可选，用于衔接检查）。
- **输出契约**：

```json
{"issues": [{"severity": "high|medium|low",
             "type": "param|structure|consistency|citation|style",
             "quote": "正文中的原文片段",
             "suggestion": "具体修改建议"}]}
```

- **重写输入**：当前正文 + issues 列表 + 同样的参数/摘要上下文；提示词要求"只修问题、保持结构，不新增未经资料支持的事实"。
- **终止**：issues 为空 → 停止；已重写 2 次 → 停止。停止后 `chapter_reviews` 最后一轮的 `issues_json` 同时写入 `chapters.review_issues_json`，随 `chapter.awaiting_confirm` 展示给用户（有 issues 不阻断交付）。
- 评审 JSON 解析失败 → 视为 1 条 `severity=medium, type=structure` 的"评审输出不可解析" issue，并停止重写（不再重试评审，避免放大成本）。

### 11.6 自动续写与截断（A8）

- 触发：写作调用 `finished_reason=length`（AgentScope 响应元信息）。
- 动作：以「继续输出，不要重复已输出内容，不要重新写标题」为追加指令续写，最多 2 次；每次续写结果直接拼接（若续写开头重复了本章标题行则剥离该行）。
- 结果：仍为 `length` → `truncated=1`，照常走评审与摘要（截断状态随 `chapter.awaiting_confirm.truncated` 展示，用户可重生成）。
- 被否：截断即失败（内容已可用，失败会浪费整章生成成本）。

### 11.7 章节确认

同 §6.3 confirm 端点。要点：
- 编辑后正文 → 重算摘要（§11.3）、清空 `stale_reasons`、`truncated` 保持原值；
- 成功确认 → 触发经验提炼（§12.1，异步，失败只记日志不影响确认）；
- 全部章节 `confirmed` → `projects.stage='completed'`，推 `project.stage`。

## 12. 经验条目库（A9 / 待定 #5）

### 12.1 提炼时机与动作分流

每章确认后**至多 1 次**提炼调用，按本章实际动作决定输入与类别：

| 本章动作 | 是否提炼 | 提炼输入 | 允许产出的 `category` / `source` |
|----------|----------|----------|-------------------------------|
| `confirm` 带编辑后正文（diff） | 是 | 原文 vs 编辑稿 diff（截断 2k 字）+ 章节标题 | `preference` / `structure` + `source=edit` |
| 意见重写（`generate` 后用户要求重写，M3 指令入口；M2 以 `writing_runs.meta_json.rewrite_instruction` 承载——审查修订 Minor-5：chapters 无此列，落 run 元数据） | 是 | 重写指令 + 前后正文摘要 | `preference` / `structure` + `source=rewrite` |
| 仅存在评审 issues（用户直接采纳） | 是 | issues 列表（type/severity/suggestion） | `review` + `source=review` |
| 无修改、无 issues | 否 | — | — |

- 模板风格锚点：大纲确认后**一次性**提炼（输入 = 模板 md 的风格特征节选 ≤4k 字，输出 ≤5 条 `preference`，`source=template`、`scope=project`）。
- 优秀样例：M2 仅保留 `source=exemplar` 的写入通道（`scope=global`），提炼触发留给 M3 的"样例导入"交互，M2 不自动执行。

### 12.2 提炼输出契约

```json
{"experiences": [{"category": "preference|structure|review|param",
                  "content": "≤120 字的祈使句式写作建议",
                  "scope": "project|global"}]}
```

约束：只提取可跨章节复用的规律；不记录本项目具体数值（数值属参数体系）；`content` 统一祈使句（"表格须显式标注单位"）；单次最多 3 条；无规律输出空数组。服务端截断 `content` 至 120 字（超出部分丢弃并记日志）。`param` 类别为 M3「参数变更规律」预留（M2 分流表不产出——审查修订 Minor-5）。

### 12.3 去重与合并

1. **归一化相同**：`normalize(content)`（去空白与标点、全角转半角）后完全相同 → 命中既有条目（同 `project_id` 或全局同 `scope`）→ `adopt_count += 1`、`updated_at` 刷新，不新建。
2. **关键词重合 ≥ 70% 且字数差 ≤ 30%** → 候选合并集；**每章最多 1 次**模型批量合并调用：输入候选新旧条目，输出合并后的条目文本，服务端以"保留原 id、更新 content、`adopt_count` 相加"落地。
3. 合并调用失败 → 全部按新增入库（去重失败不阻断，宁多勿漏）。
4. 被否：每章多次模型合并（成本随章节数线性上涨，收益低）；纯 embedding 去重（M2 不做向量）。

### 12.4 召回与 global 限流

- **写作召回**：`category ∈ {preference, structure}`，top-5，注入格式为短句列表，总长 ≤600 字。
- **评审召回**：`category = review`，top-5，注入 ≤600 字。
- **排序**：先项目级（`scope='project'`，同项目）后全局；同级按 `adopt_count` 降序、`updated_at` 降序；检索走 `experiences_fts`（trigram `MATCH`，查询词 = 本章标题与 `outline_note` 按**空白与标点切分**后的 ≥3 字词条（审查修订 Minor-8）；FTS 无命中时回退 `LIKE '%词%'` 查 `content` 列——触发条件与 M1 §9.1 不同（此处按无命中回退，非按词条长度分流），特此区分）。
- **global 限流（启用）**：仅 `source ∈ {template, exemplar, review}` 的条目可进入全局库；`source ∈ {edit, rewrite}` 一律 `scope='project'`（用户个人修改不外溢）。全局召回时，若同类别项目级条目 <3 条，才用全局条目补足到 5 条；项目级已达 3 条则不再注入全局（防止跨项目偏好污染）。服务端在入库侧与召回侧各校验一次。

### 12.5 数据范围

- 项目级条目在项目删除时级联删除（`ON DELETE CASCADE`）；全局条目不受项目删除影响。
- `source_chapter_id` 在章节删除时置 NULL（保留经验内容，失去出处指针）。
- M2 不提供经验编辑/删除 API（§19）。

## 13. 提示词骨架

> 模型与温度：默认 `qwen-plus`（`SOLUTION_WRITER_MODEL`），`SOLUTION_WRITER_MODEL_STRONG`（默认 `qwen-max`，审查修订 Minor-4：仅供 `review` purpose 可选切换，其余 purpose 固定主模型）；温度 写作 0.6 / 评审 0.2 / 摘要 0.2 / 经验 0.2 / 参数抽取 0.2 / 摘要压缩 0.2 / 大纲 0.4（`SOLUTION_WRITER_TEMPERATURE_OUTLINE`，审查修订 Minor-4 入 §15）。

### 13.1 参数抽取（system）

```
你是技术方案参数提取助手。目标：在项目资料中找到所有可作为方案核心数据的参数
（设备型号/数量/规格、用户规模、带宽、工期、预算、面积、温度等级等）。

可用工具：
- search_ranked(query, category, top_k)：关键词 ranked 检索，返回带 citation 的片段；
- locate_chunk(file, line)：把行号定位为 citation（agentic 模式）；
- Grep/Read/Glob：直接检索解析后的 markdown（Grep/Glob 用相对路径，Read 用绝对路径）。

规则：
1. 只提取资料中明确出现的事实；不推断、不换算、不补全。
2. 名称用规范名词短语（如「核心交换机型号」「工期」「机房面积」），单位与数值分离
   （「90 天」→ name=工期, value=90, unit=天）。
3. 同名同值合并为一条，citations 最多 5 条；同名不同值分条输出。
4. citations 必须原样复制工具返回的 citation 串，不得自行编造。
5. 同一表头下重复记录超过 10 行的表格，不逐行抽取，只输出 1 条 kind=table：
   name=表标题/章节名，value=「列: …；取值域: …」摘要。
6. 找不到参数时输出 {"params": []}。

输出：严格 JSON，不要额外文字：
{"params":[{"kind":"item|table","name":"…","value":"…","unit":"…","citations":["…"]}]}
```

### 13.2 大纲（system）

```
你是技术方案大纲规划者。目标：为「{project_name}」规划一份技术方案的大纲。

参考材料：
- 模板结构（若有）：{template_outline}
- 已确认参数：{params_block}
- 结构类经验：{experience_block}

要求：
1. 输出 Markdown 大纲：章标题用 # / ## / ### / ####（最多四级），每个标题下用 1–3 个
   短句写本章要点（写什么、依据什么资料），不写正文、不写代码块。
2. 结构优先参考模板的章节组织；无模板时采用「项目概述 / 需求分析 / 总体设计 /
   技术方案 / 实施计划 / 风险与保障」骨架，按项目实际增删。
3. 章节数 5–12；标题具体（避免「其他」「杂项」）；要点须体现本章会用到的已确认参数。
4. 只输出大纲 Markdown，不要解释。
```

### 13.3 章节写作（system）

```
你是技术方案写作助手。目标：为「{project_name}」撰写第 {order_index}/{total} 章。

本章：{title}
本章要点：{outline_note}
全文大纲：{outline_toc}
已确认参数（本章只可使用以下数值）：{params_block}
前序章节摘要：{summaries}
写作经验：{experience_block}

工具使用：
- 需要资料证据时用 Grep/Glob（相对路径，基准目录为本项目 files/ 目录）与 Read（必须绝对路径，
  形如 {project_files_dir 绝对路径}\\<fid>\\parsed\\full.md）；
- 引用资料时保留 citation 展示串；图片引用统一写
  ![](/api/projects/{pid}/images/<img_id>/content)（审查修订 I6：服务端可解析、
  多文件无歧义；只用检索到的真实 img_id）。

写作要求：
1. 只输出本章正文 Markdown，以 `{heading_prefix} {title}` 开头；不输出上级标题、不输出
   其他章节内容、不输出思考过程或结语。
2. 数值必须来自已确认参数；资料中未确认的数值需标注出处或省略。同名多值时按本章语境
   选择并说明依据。
3. 与前文的衔接依赖前序章节摘要，不要重复前章内容，也不要复述其结尾段落。
4. 表格用 Markdown 表格，参数须带单位；结构完整（概述—详述—结论/注意点）。
5. 篇幅目标 {target_chars} 字左右，保持信息密度，不堆砌形容词。
```

- `target_chars` 取值（2027-01-01 裁决，覆盖审查修订 I7 的固定默认 3000；同日补充「每章可给大概字数」）：优先级 **章节级用户值 `chapters.target_chars`（generate 请求体可选传入，>0，跨重生成保留）> 显式配置 `SOLUTION_WRITER_CHAPTER_TARGET_CHARS` > 模板中位数 > 2000**。模板中位数 = 首个 `category='template'` 且 completed 文件的 full.md 按 level-1 标题（代码围栏外）切章，各章**正文**字数（去空白，不含标题行与代码块）取中位数，clamp 到 [500, 4000]；无模板或切不出章时回退 2000。章节级列由 `002_chapter_target_chars.sql` 新增（001 已应用不可改）。

### 13.4 评审（system）

```
你是技术方案评审专家。对给定章节做一次严格评审，只输出问题，不改写正文。

评审维度：
- 参数一致性：正文数值是否与「已确认参数」逐项一致；是否使用了未确认数值；
- 资料支撑：关键结论是否有资料依据（引用串是否真实来自检索结果）；
- 结构完整性：本章要点是否覆盖，是否有缺失小节；
- 前后一致性：与前序章节摘要是否有冲突或重复；
- 术语与格式：术语是否统一，表格/图片/编号是否规范。

输出严格 JSON：
{"issues":[{"severity":"high|medium|low","type":"param|structure|consistency|citation|style",
            "quote":"正文原文片段","suggestion":"具体修改建议"}]}
无问题时输出 {"issues":[]}。
```

### 13.5 章节摘要（system）

```
为下面章节生成不超过 300 字的结构化摘要，供后续章节写作参考。
固定四段（用短标签，不写其他内容）：
结论：本章确定的方案结论（1–2 句）
决策：本章做出的关键设计选择及理由（1–2 句）
参数：本章引用的参数名与数值，原样保留数值与单位
约束：对后续章节的约束点（接口/前置条件/不可变更项）
只写事实，不评价文风，不引入章节中没有的信息。
```

### 13.6 摘要压缩（system）

```
把以下「前序章节摘要集合」压缩到 {budget} 字以内，供后续章节写作使用。
要求：只做删减与合并，不引入任何新事实；所有参数数值必须原样保留；保留章节先后顺序；
不要添加评价或总述性结论。
```

### 13.7 经验提炼（system）

```
输入：章节标题、用户动作（编辑差异 / 重写意见 / 评审问题）、相关片段。
任务：提炼可跨章节复用的写作或评审规律，输出严格 JSON：
{"experiences":[{"category":"preference|structure|review|param",
                 "content":"≤120 字祈使句式的可执行建议","scope":"project|global"}]}

规则：
1. 只提炼规律，不复述本项目具体数值与专有细节；
2. content 必须可直接作为后续写作/评审的指令（例：「表格须显式标注单位」）；
3. 单次最多 3 条；没有可复用规律时输出 {"experiences":[]}；
4. scope 默认 project；仅当规律具备跨项目通用性（模板/样例/评审共性）时才用 global。
```

## 14. AgentScope 装配

- **模型工厂（可注入）**：`agents/models.py::build_model(settings, purpose: str) -> ChatModel`，按 `purpose ∈ {writing, review, summary, outline, extract, distill}` 取模型名与温度。`model_factory` 作为 **AppContext 新字段**（与 db/settings/parser_provider_factory 同型，衔接 PR #19 重构后的组合根，I1），`create_app(..., model_factory=None)` 注入，测试用 `FakeModel`（§16）。
- **实测签名（AgentScope 2.0.13 安装包核对；M1 仅实测过文件工具，模型类未实例化——审查修订 Minor-3）**：`DashScopeChatModel(credential=DashScopeCredential(api_key=...), model="qwen-plus", stream=True, context_size=131072)`；`Agent(name, system_prompt, model, toolkit=..., model_config=...)`；`Agent.reply(Msg | list[Msg])`；`Agent.reply_stream(...)` 产出 `TextBlockDeltaEvent.delta`；`Toolkit(tools=[...])` + `add_tool`；`FunctionTool(func, name, description, input_schema)`；`UserMsg(name, content)` 工厂；`Msg.get_text_content()`。
- **工具集装配**：
  - 写作 / 评审：`build_project_toolkit(project_files_dir)`（M1 通道一，Grep/Read/Glob）+ `FunctionTool(locate_chunk)`（评审需要按行定位引用时可用）；
  - 参数抽取：按 `SOLUTION_WRITER_PARAM_RETRIEVAL` 装配（§9.1），`search_ranked` 以 `FunctionTool` 包装 `services/search.py::search_project`，闭包绑定 `db` + `project_id`；
  - 大纲 / 摘要 / 提炼 / 压缩：无工具（纯文本调用）。
- **流式消费**：`reply_stream` 逐事件解析，`TextBlockDeltaEvent` → SSE `chapter.delta`；同时累积全文；响应元信息取 `finished_reason` 判断续写（§11.6）。
- **资源生命周期**：每次 run 新建 `Toolkit` 与 `Agent`（避免跨项目状态泄漏），run 结束即释放；`LocalBackend` 的 workdir 固定为 `data/projects/{pid}/files`。
- 被否：全局单例 Agent（多项目并发下工具 workdir 与经验注入互相污染）；AgentScope 长期记忆（D13 已否决）。

## 15. 配置项汇总（M2 新增）

| 变量 | 必填 | 默认 | 说明 |
|------|------|------|------|
| `DASHSCOPE_API_KEY` | M2 必填 | — | 模型调用；缺失时写作端点 503 `model_unavailable`（与 M1 的 `parse_unavailable` 同型语义） |
| `SOLUTION_WRITER_MODEL` | 否 | `qwen-plus` | 主模型 |
| `SOLUTION_WRITER_MODEL_STRONG` | 否 | `qwen-max` | 备用强模型（按 purpose 切换） |
| `SOLUTION_WRITER_PARAM_RETRIEVAL` | 否 | `ranked` | `ranked` / `agentic` / `both`（§9.1） |
| `SOLUTION_WRITER_PARAM_CANDIDATE_LIMIT` | 否 | `60` | 非冲突候选上限（§9.3） |
| `SOLUTION_WRITER_CONTEXT_SUMMARY_BUDGET` | 否 | `3600` | 前序摘要预算（字符）（§11.4） |
| `SOLUTION_WRITER_CHAPTER_MAX_TOKENS` | 否 | `4096` | 单次写作输出上限（影响续写触发） |
| `SOLUTION_WRITER_MAX_REWRITES` | 否 | `2` | 自动重写次数上限（§11.5） |
| `SOLUTION_WRITER_MAX_CONTINUATIONS` | 否 | `2` | 自动续写次数上限（§11.6） |
| `SOLUTION_WRITER_SUMMARY_MAX_TOKENS` | 否 | `512` | 摘要 / 压缩输出上限 |
| `SOLUTION_WRITER_TEMPERATURE_WRITING` | 否 | `0.6` | 写作温度 |
| `SOLUTION_WRITER_TEMPERATURE_OUTLINE` | 否 | `0.4` | 大纲生成温度（审查修订 Minor-4） |
| `SOLUTION_WRITER_CHAPTER_TARGET_CHARS` | 否 | 空（自动） | 章节篇幅目标字数；章节级用户值 > 本配置 > 模板各章字数中位数（clamp 500–4000）> 2000（§13.3，2027-01-01 裁决） |
| `SOLUTION_WRITER_TEMPERATURE_REVIEW` | 否 | `0.2` | 评审 / 摘要 / 经验 / 抽取温度 |

沿用 M1：`SOLUTION_WRITER_DATA_DIR`、`MINERU_API_TOKEN` 等不变。

## 16. 测试策略（待定 #9 的 M2 部分）

- **模型注入**：`model_factory` 钩子 + `FakeModel`（按 system_prompt 关键词返回预设：抽取返回 JSON 参数列表；写作返回流式文本块并可控 `finished_reason`；评审返回 issue JSON；摘要/提炼返回固定文本）。所有模型调用在测试中零网络。
- **单测（纯函数 / repository）**：
  - 参数：名称归一、`(规范名,单位,值)` 合并与 `occurrences`、冲突组派生、60 条截断（冲突不占额度）、`rejected` 抑制、用户新增项字段、0 参数确认门禁；
  - 大纲：标题层级解析（含 `#####` 并入、代码块内 `#` 忽略）、同名重复标题匹配、再确认的保留/新增/删除/409 判定、order_index 偏移重排；
  - 章节状态机：§5.3 全迁移 + 各 409 前置条件；
  - 上下文：预算裁剪（目录截断、参数筛选命中优先/补频/rejected 排除）、摘要拼接与 rollup 命中/失效/硬截断；
  - 摘要：hash 变化重算、失败标记 `summary_stale`；
  - 经验：去重 +1、关键词重合合并触发、global 限流（source 白名单、<3 条补足）、召回排序；
  - stale：命中/未命中/`params_pending` 不联动/批量 recheck；
  - 门禁与互斥（审查修订 Minor-10）：`project_stage_invalid` 各端点矩阵、`params_busy`/`chapter_busy`/`outline_busy`、`PUT /outline` 的 version 语义、`connected.project` 载荷断言；
  - citation 白名单：非白名单引用被丢弃且 `note=citation_unverified`；`locate_chunk` 行号落在块内/块间/越界三种情形。
- **集成（真 SQLite 临时库 + TestClient + FakeModel）**：参数确认 → 大纲生成/编辑/确认 → 逐章生成（含 1 次重写）→ 确认 → 汇总 Markdown 全链路；SSE 事件序列断言（`chapter.started → chapter.delta… → chapter.review → chapter.awaiting_confirm`）；重启恢复（直接构造 `running` 行再跑 lifespan，断言转 `failed(interrupted)`）。
- **不做的**：真实模型质量回归（由 §9.6 评测脚本离线执行，人工看结果）。

## 17. M2 验收标准映射（对照 roadmap）

| roadmap M2 验收 | 本设计支撑 |
|-----------------|------------|
| 参数确认 | §9 抽取/确认/抑制 + §6.3 params 端点 + SSE `params.*` |
| 大纲 | §10 生成/编辑/确认 + `chapters` 落库 |
| 逐章生成 + 评审 | §11 流水线（写作→评审→重写→续写→摘要）+ SSE 流式 `chapter.delta` |
| 逐章确认 | §11.7 + `confirm`/`recheck` 端点 + 参数变更 `stale` 联动（§9.5） |
| Markdown 汇总 | `GET /document`（§6.3） |
| 修改被记录并提炼为经验，后续章节可检索 | §12 提炼/去重/召回 + `experiences_fts` |
| 全程 API 可验证 | §6 全部端点 + §7 SSE（curl 可消费），无需前端 |

## 18. 实现切片建议（纵向，每步可验证）

1. `001_m2.sql` + `stage` 门禁 + repositories（params / outlines / chapters / experiences / runs）+ 重启恢复骨架；
2. 参数抽取（`ranked` 模式）+ `locate_chunk` + 归一/分组/截断 + params API + `rejected` 抑制；
3. 大纲生成 / 编辑 / 确认（解析落 chapters，含再确认与 409 判定）；
4. **上下文预算装配（`services/context.py`）+ 章节摘要（`services/summary.py`）+ rollup 压缩与失效**（审查修订 I2：流水线的依赖前置）；
5. 逐章写作流水线（组装 → 写作 → 评审/重写/续写 → 摘要）+ SSE 流式事件；
6. 经验提炼 / 去重 / 召回 / global 限流 + 模板锚点；
7. 参数变更 `stale` 联动 + `recheck`/`recheck-all` + `document` 汇总；
8. `scripts/eval_params.py` 可运行骨架（2027-01-01 裁决：真实 A/B 跑数与达标线回填暂缓，标注就绪后另行执行）。

## 19. 开放问题

| # | 问题 | 当前处理 | 待定时间 |
|---|------|----------|----------|
| 1 | 大纲生成温度（未在裁决中单列） | 暂定 0.4，可按实测调整 | 动工前可覆盖 |
| 2 | 章节目标字数与 `max_tokens` 的匹配（4096 ≈ 2500–3500 中文字，可能频繁触发续写） | 目标字数取模板各章中位数（§13.3，2027-01-01 裁决）；默认 4096 + 续写 ≤2 次；实测后续写频率高则调大 | 切片 5 实测后 |
| 3 | 已确认章节被编辑后，后续章节摘要未自动失效 | 仅当该章为参数变更命中时才标 `stale`；正文级联影响暂不追踪 | M3 交互完善时评估 |
| 4 | 同项目并发上传解析与写作的 UX（解析排队、写作拒绝） | 文档化差异（§5.5），前端提示待 M3 | M3 |
| 5 | 全局经验条目的人工清理（错误经验长期驻留） | M2 只靠 `adopt_count` 与召回排序淘汰 | M3 |
| 6 | 汇总文档的封面/页眉/目录 | M2 只拼接章节正文 | M3 导出 |
| 7 | `agentic` 模式的抽取延迟与成本（多轮工具调用） | 默认 `ranked`；A/B 数据回填后再决定是否切换默认 | 切片 8 后 |

## 20. 裁决记录（已确认，2026-12-31）

| # | 事项 | 确认裁决 | 决策条目 |
|---|------|----------|----------|
| 1 | 参数检索通道 | 双工具可配置，默认 `ranked`；`agentic` 必须带 `locate_chunk` 确定性锚定；A/B 用 `eval_params.py`（§9.1/§9.6） | D28 |
| 2 | 参数粒度 | 分组键 `(规范名, 单位)`；同值合并、同名不同值全留为冲突组且不占额度；候选上限 60；同构表格 >10 行抽列名+取值域；清单按名排序（§9.3） | D29 |
| 3 | 参数确认 | 无 candidate 残留、一键全采纳、rejected 抑制、用户新增 `modified`+`source=user`、0 参数显式确认、只注入 confirmed/modified（§9.4） | D29 |
| 4 | 大纲 | Markdown 唯一真相；`#####` 并入；确认解析为 chapters；再确认保留正文/新增 pending/删已确认章 409（§10） | D30 |
| 5 | 章节摘要 | 评审后独立生成、≤300 字四段结构化、`summary_source_hash`、失败不阻断（§11.3） | D30 |
| 6 | 上下文预算 | 输入约 12k 分块预算、不含上一章结尾原文、参数命中优先补频、rejected 不注入、证据不预注入（§11.2） | D31 |
| 7 | 摘要压缩 | 超预算调模型压缩、`chapter_rollups` 缓存与按章失效、仍超则硬截断记日志（§11.4） | D31 |
| 8 | 评审与失败 | 每版评审 1 次、重写 ≤2、issues 照常交付、`model_error(retryable)`、续写 ≤2、`chapter_busy`/`chapter_confirmed`（§11.5/§11.6） | D32 |
| 9 | 经验库 | 每章确认后 ≤1 次按动作分流提炼、字段约束、归一化去重 +1、≤1 次批量合并、召回 top-5/≤600 字、global 限流、模板锚点 ≤5 条（§12） | D33 |
| 10 | 参数变更联动 | 只标 confirmed 且正文含名或旧值、`stale_reasons`、regenerate 或 recheck 解除、批量复核、`params_pending` 不联动（§9.5） | D34 |
| 11 | 并发与恢复 | 解析与写作共用项目锁、写作串行跨项目并行、重启非终态转 `failed(interrupted)` 不自动重跑（§5.5） | D35 |
| 12 | 范围与模型 | §1 范围/非目标；默认 `qwen-plus` 可切 `qwen-max`；写作 0.6、评审/摘要/经验 0.2（§1/§13） | D28–D35 |
