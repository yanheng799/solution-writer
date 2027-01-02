# 系统架构评审（M1–M4 交界处）

> 评审对象：`solution-writer` 现有分层与实体模型，在 M4 计算书 / 附表 / 附件落地前的适配度。
> 方法：静态阅读代码与 M1–M3 设计文档、对照 M4 需求（计算书、附表 207 基塔、四段式导出），
> 不含运行时压测。结论按「会返工的程度」排序，而非代码质量。
>
> **裁决状态（2027-01-02 对齐）**：本评审各条目已经 grill-with-docs 逐项裁决，权威结论见
> [decisions.md](decisions.md) D36–D47 与 [requirements.md](requirements.md)（需求基线 v1，优先级最高）。
> 本文保留评审的问题诊断与论证过程作为裁决背景；与决策记录冲突处一律以 D 编号为准，
> 具体修订在各节内以「裁决」标注。评审稿中的「现状」描述若与合并后代码不符，已按代码事实更正并标注「现状更正」。

## 1 结论摘要

| # | 问题 | 等级 | 影响面 | 最小动作 |
|---|---|---|---|---|
| A1 | 缺文档装配模型，导出直连 repo | P0 | 计算书、附表、附件全部导出 | 抽 blocks 纯数据层 |
| A2 | 参数模型无类型/版本/签核 | P0 | 计算绑定、审计、失效链 | 参数版本化 |
| A3 | `stage` 单字段当权威状态，且挂在 project 上 | P0 | 新增阶段牵动前后端；多方案无法表达 | stage 下移 document 并派生化 |
| A4 | 引用关系藏在 JSON | P0 | 失效传播、导出门禁查询 | `chapter_refs` 关系表 |
| A5 | 缺方案（document）与工法（procedure）实体 | P0 | 多方案各自成文无法表达 | 新增 `documents` / `procedures` |
| ~~A6~~ | ~~外部工具取数无统一网关~~ | ~~P0~~ | ~~塔型库、组塔方案库接入~~ | **本轮推迟（D42）**：仅预留出处枚举，不建表不接网关 |
| B1 | 工法/方案类型不是实体 | 并入 A5 | 多工法裁剪 | 随 A5 落地 |
| B2 | 三套版本化知识各自为政 | P1 | 改 skill 影响历史项目 | 知识包 + 项目锁版本 |
| B3 | 前后端契约双写 | P1 | 每次加字段改三处 | OpenAPI 生成类型 |
| B4 | 事件总线在内存 | P1 | 多 worker/重启 | job 表 + 单消费 |
| B5 | 前端单 hook 承载全域 | P1 | 加 calc 后失控 | 按域拆 hook |
| C1 | 无鉴权、无操作者身份 | P2 | 确认动作不可审计 | actor 贯穿 |
| C2 | 单库容纳全部项目 | P2 | 大项目写锁 | 分库/归档策略 |
| C3 | 长任务无队列与恢复 | P2 | 计算/导出中断 | 与 B4 合并 |

总体判断：分层（api / services / repositories / parser / agents）与纯函数化的领域逻辑（如
`services/calc/engine.py`）是正确的；真正的问题不在分层，而在**实体建模仍停留在「单文档」时代**——
一个 project = 一份方案、一套参数、一份计算、一张大纲。而真实场景是
「一个标段 → 多种工法 → 多基塔/多工况 → 一份含附表与计算书的厚文档」。
A1–A4 是同一件事的四个侧面：**文档 = 由带版本、可引用、可装配的实体组成**。

## 2 P0：现在不定，后面必返工

### A1 文档装配模型（blocks）

> **裁决 D46（采纳）**：blocks 为唯一渲染面（本期四来源）；python-docx 以方案模板 docx 为样式底；
> 目录用 Word TOC 域非静态假目录；公式 OMML 优先、文本兜底；附表清单绑定时解析锁定=导出契约。
> **现状更正**：评审稿称「导出由 `services/document.py` 直接读 chapters 拼成 docx」**失实**——
> `services/document.py` 现为纯字符串装配（`assemble_document` 只按 `order_index` 用空行连接各章
> `content_md`，无任何 repo/IO、不产 docx）；真正的缺口是 **docx 渲染器与附表尚未实现**
> （`api/export.py` / `services/export.py` 不存在，前端 `getDocx` 仅 mock 有实现）。

问题（按现状更正后）：现有装配只产 Markdown 全文，M4 需要「封面 + 正文 + 计算书 +
附表 + 附件」四段式；若各段继续由渲染器直读 chapters / calc / tables / files 四类 repo，
渲染器会退化为按来源分支的 if 堆，且「正文与附件同源」的校验无处安放。

改造草案：

```python
# services/document/blocks.py（纯数据，无 IO）
@dataclass(frozen=True)
class Block:
    kind: str            # heading | paragraph | table | formula | figure | attachment | callout
    text: str = ""
    level: int = 0
    meta: dict = field(default_factory=dict)   # 表格列定义、公式 LaTeX、图片 id、来源快照

@dataclass(frozen=True)
class Section:
    title: str
    level: int
    blocks: list[Block]

@dataclass(frozen=True)
class Document:
    title: str
    sections: list[Section]
    attachments: list[Section]
```

- 各来源只产出 blocks：章节 → paragraph；计算项 → formula（含 substituted / value / checks 快照）；
  附表 → table（列定义 + 行）；附件 → attachment（文件 + 页码范围）。
- 渲染器 `render_docx(document)` 只认 blocks。
- 「正文与附件同源」由同一个 `formula` block 承载，而非两处各写一遍。

验收：同一份计算项既出现在正文引用位置、又出现在附件1，渲染出的数值与 `calc_runs.version` 一致；
新增一种块类型（如附表分组表头）不改渲染器主流程。

### A2 参数版本化

> **裁决 D37（采纳修订）**：不拆两表——单表 `param_items` 加 `document_id` 判别层级（NULL=标段参数），
> 唯一性用两个**部分唯一索引**；`param_versions` 按「层级×方案」粒度快照（不可变、只增不改）；
> `data_type`（text/number/enum）**本期仅加列**，写入校验待单位机制明确后做；评审稿的
> `bound_algorithm` 反向索引列不再单独引入——输入绑定改由算法侧 `ParamSpec.source`+binding 承担（D39）。

现状：`param_items` 为扁平键值（`value TEXT` + 四态 status），无类型、无版本、无签核人。
（[001_m2.sql](../../src/solution_writer/migrations/001_m2.sql) 参数表段）

计算书需要：类型（数值/单位/枚举）、版本（v1→v2）、确认人/时间、与算法输入绑定。
现有结构回答不了「出稿时用的是哪一版参数」，也无法支撑「参数变更 → 计算 stale → 章节 stale」的审计链。

改造草案：

```sql
-- 参数版本快照：每次总工确认生成一版（不可变）
CREATE TABLE param_versions (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  snapshot_json TEXT NOT NULL,        -- [{canonical_name, value, unit, data_type, status}]
  confirmed_by TEXT,
  confirmed_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (project_id, version)
);

ALTER TABLE param_items ADD COLUMN data_type TEXT NOT NULL DEFAULT 'text'
  CHECK (data_type IN ('text', 'number', 'enum'));
ALTER TABLE param_items ADD COLUMN bound_algorithm TEXT;   -- 反向索引：该参数被哪些算法使用
```

- `value` 仍为当前值（向后兼容），版本快照只增不改；
- 计算项输入记录 `param_version`，出稿时可答「用的是第几版」；
- 非法类型在写入时校验（number 必须可解析，enum 必须命中候选集）。

验收：改一个参数产生新版本；引用该参数且已确认的计算项自动 stale；
导出记录中能追溯参数版本与确认人。

### A3 stage 派生化

> **裁决 D43（重写）**：归属下移到**方案（document）**、五值 `params_pending → calc_pending →
> outline_pending → writing → completed`；`derive_stage` 纯函数为唯一写入者，存量列降为门禁唯一读取源、
> 同事务重算落库 + 对账测试。**原伪代码作废**（分支方向错、漏 `completed` 路径，且实际 CHECK 是 5 值）——
> 权威表述见 decisions.md D43。`projects.stage` 退役为迁移期兼容缓存（新代码不读不写）。

现状：`projects.stage` 是单枚举权威字段（materials / params_pending / outline_pending / writing /
completed）。按需求基线，阶段属于**方案**而非标段（见 A5），且实际已有四根状态轴：参数版本、计算版本、大纲版本、章节状态（pending/writing/
awaiting_confirm/confirmed/stale/failed）。加 calc 后会出现「stage=writing 但存在 stale 章节」这类矛盾态，
且每次新增阶段要改 CHECK 约束与前端多处判断。

改造草案：

```python
# services/stage.py（纯函数）
def derive_stage(params, calc_items, outline, chapters) -> str:
    if not chapters:                # 无章节
        if not params:  return "materials"
        if not all_confirmed(params): return "params_pending"
        if calc_pending(calc_items):  return "calc_pending"
        if not outline_confirmed(outline): return "outline_pending"
    return "writing" if any(c["status"] != "confirmed" for c in chapters) else "completed"
```

- `stage` 列保留但改为**缓存/展示**，不再由业务写入；
- 接口响应字段不变（前端兼容），新增 `stage_detail` 暴露四轴状态；
- 新增阶段只需改派生函数与枚举，不牵动其它层。

验收：任意实体状态组合下 `stage` 与派生一致；删除一次「写 stage」的代码后全量测试仍绿。

### A4 引用关系表

> **裁决 D44（采纳修订）**：`chapter_refs` 结构照案（主键+反查索引、双写、JSON 降为展示缓存）；
> 本期 `ref_type ∈ {param, calc, image}`——评审稿的 `skill` 属写法层**不进失效链**，`table` 待附表切片；
> 引用主通道收紧为**占位符** `{{calc:key}}`/`{{param:name}}`（修订 calc-design §7.3），
> 确定性数值扫描降为兜底校验。

现状：章节引用参数用 `stale_reasons_json`；拟新增 `calc_refs_json`；skills 用 `skill_refs`。
JSON 适合展示，但无法回答「哪些章引用了 `anchor_capacity`」「该计算项被哪些章引用」——
而这正是失效传播与导出门禁的核心查询。

改造草案：

```sql
CREATE TABLE chapter_refs (
  chapter_id TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
  ref_type   TEXT NOT NULL CHECK (ref_type IN ('param', 'calc', 'image', 'skill', 'table')),
  ref_id     TEXT NOT NULL,
  ref_version INTEGER,
  created_at TEXT NOT NULL,
  PRIMARY KEY (chapter_id, ref_type, ref_id)
);
CREATE INDEX idx_chapter_refs_target ON chapter_refs(ref_type, ref_id);
```

- JSON 字段保留为展示缓存（避免前端多一次请求），写入时双写、以关系表为准；
- 失效传播：`SELECT chapter_id FROM chapter_refs WHERE ref_type='calc' AND ref_id=?` 一条 SQL；
- 导出门禁：按 `ref_version` 与当前 confirmed 版本比对。

验收：计算项版本变化后，受影响的章节集合与关系表查询一致（含 0 章引用时不误伤）。

### A5 方案（document）与工法（procedure）实体

> **裁决 D36（采纳为多方案边界核心）**：project=标段容器，新增 document=方案成文单元；
> 资料/数据集/标段参数标段级共享，工法/方案参数/计算书/大纲/章节/引用/阶段/导出/模板/样例/经验下沉方案级。
> **D40 修正 `procedures` 表**：附表/附件清单**不写在工法里**，改由方案绑定的模板 docx 决定；
> `procedures` 只承载 `algorithm_keys[]`（引用全局算法子集）+ `data_requirements`（由算法 `source=dataset_extreme` 派生）
> + skill 覆盖层 + `default_template_key`，`skeleton_json` 与附表职责相应精简。混合=一个预置工法 key。

现状：`projects` 同时承担「标段」与「文档」两种语义——`stage`、参数、大纲、章节、计算书全挂
project。需求是一个标段可有多个方案、各自成文，且计算书随方案。缺这一层，
「多方案」只能靠多建项目模拟，标段级共享（清册、标段参数）随之重复。

改造草案：

```sql
CREATE TABLE documents (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  procedure_key TEXT NOT NULL,           -- 工法：决定骨架与计算书条目集
  name TEXT NOT NULL,
  stage TEXT NOT NULL,                   -- 缓存列：由 derive_stage 写，不作业务真值
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE (project_id, name)
);

CREATE TABLE procedures (
  key TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  version INTEGER NOT NULL,
  skeleton_json TEXT NOT NULL,           -- 章骨架
  algorithm_keys_json TEXT NOT NULL,     -- 计算书条目集
  skill_overrides_json TEXT NOT NULL,    -- 工法覆盖层（只写差异）
  updated_at TEXT NOT NULL
);
```

- 参数拆两层：标段级（电压等级、标段号、线路长度）与方案级（抱杆型号、额定吊重、最大幅度），
  用 `scope + owner_id` 区分，避免两套表；
- `outlines / chapters / calc_items` 增 `document_id` 并回填默认方案；
- 接口路径扩为 `/api/projects/{pid}/documents/{did}/...`，旧路径保留一层转发，
  避免前端一次性改完。

验收：同一标段内两份不同工法方案并行推进，参数、计算书、章节、导出互不干扰；
存量单方案数据自动归入默认方案，既有测试全绿。

### A6 外部工具网关

> **裁决 D42（本轮整体推迟）**：对接协议（HTTP/MCP/直连）与塔型库/组塔方案库均未定，用户明确
> 「还没想好，推迟」——**本轮不建 `tool_providers` / `tool_calls` 表、不做网关、不对接任何工具**。
> 架构仅预留扩展位：数据集出处枚举含 `tool_call`、参数 `source` 将来加 `tool`；后续接入按本节方案落地，
> 不影响 D38/D39 已锁的数据结构。需求 §5.7 视为**已裁方向、未排期实现**。以下草案保留作将来实施方案。

现状：塔型参数与组塔方案数据在系统之外，目前没有任何调用通道；若靠模型「凭记忆补」，
数据不可信且无法追溯。

改造草案：

```sql
CREATE TABLE tool_providers (
  name TEXT PRIMARY KEY,                 -- 如 tower_type_query
  kind TEXT NOT NULL,                    -- http | mcp | db
  endpoint TEXT NOT NULL,
  auth_ref TEXT,                         -- 凭证引用（不落明文）
  schema_json TEXT NOT NULL,             -- 入参/出参 JSON Schema
  version INTEGER NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE tool_calls (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL REFERENCES tool_providers(name),
  document_id TEXT,
  params_json TEXT NOT NULL,
  result_digest TEXT,                    -- 结果摘要（大结果落数据集，不落库）
  status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
  error_message TEXT,
  actor TEXT, duration_ms INTEGER,
  created_at TEXT NOT NULL
);
```

- 调用层 `services/tools/gateway.py`：入参校验 → 调用 → 出参按 schema 校验 → 落数据集或参数；
- 失败必须显式降级（提示「数据未取得」），禁止模型猜测替代；
- 取回结果进入数据集后与文件导入同构，后续极值/计算/导出不关心来源。

验收：塔型参数经工具取回并落为数据集；工具不可用时页面明确报错且不产生假数据；每次调用可查。

## 3 P1：这一两个里程碑内会疼

### B1 工法与方案类型实体化

> **裁决 D40（采纳并上调）**：工法=全局版本化知识包（所有标段共享同一份，方案绑 `procedure_key@version`），
> 承载算法集/数据需求/skill 覆盖层/默认模板；**附表与附件清单移出工法，归方案模板 docx 解析**；
> 混合=预置工法单 key。经 D38 从 P1 上调，与 A5 同批落地。

现状：工法只是 `settings.skills_procedure` 字符串，决定 skill 覆盖层与算法集，无法按项目选择、
无法做多工法对比、无法在 UI 呈现差异。

改造：`procedures(key, name, skeleton_json, algorithm_keys_json, skill_overrides_json, version)` +
`projects.procedure_key`；settings 仅保留默认值。**这一步也是「不同工法不同模板」的落点**——
骨架统一、差异下沉到清单与覆盖层。

### B2 知识包与版本锁定

> **裁决 D47（采纳收口）**：方案创建即钉 `procedure@vN`；升级=总工显式换版，复用 D41 stale 传递闭包 +
> D44 `chapter_refs` 反查影响面，不建平行失效机制、不静默回溯；算法每条显式 `version`，registry 文件改动
> **不自动 stale 历史 confirmed 项**（审计稳定 > 自动感知）。SSE 契约门禁同批落地（见 B3 更正）。

现状：模板文件（docx/md）、章节 skill（目录树）、算法注册表（Python 常量）三套版本化知识，
无统一发布与回滚流程。改一个 skill 会影响所有历史项目重算，风险高。

改造：统一 manifest（`pack_key@version` + 文件校验和），项目创建时**锁定版本**；
升级需显式触发并按 A4 计算影响面。短期可用文件 manifest + `projects.knowledge_version` 实现。

### B3 契约由 OpenAPI 生成

> **裁决 D47（SSE 部分已收口，M4-2 已合并）**：事件名已单一事实源化——`src/solution_writer/event_names.py`
> 为权威清单，`tests/test_sse_contract.py` 五向对账（publish 调用点 / client.ts 订阅 / mock.ts 广播 /
> useWorkspace 分发 / sse.py 成帧），并列为**每片合并验收前置**；已修 `outline.updated`→`outline.completed`
> 错配、清死订阅、补 `file.parse.status` 等，mock 同步收敛。**REST 字段级双写**（`typeof mockApi` 手工对齐、
> 生成 `schema.d.ts`）仍留 P1，待批次 C 处理。

现状：`frontend/src/api/index.ts` 用 `typeof mockApi` 对齐类型，`client.ts` 与 `mock.ts` 手工同步。
已出现漂移：mock 的 skill 覆盖度靠硬编码中文关键字推导。

改造：`scripts/gen_api_types.mjs`（openapi-typescript）生成 `src/api/schema.d.ts`，CI 校验 diff；
mock 只造数据、复用生成的类型，不再复制契约。

### B4 事件总线与长任务

现状：`event_buses` 挂在进程内 `AppContext`，多 worker 即失效；写作靠 asyncio 后台任务 +
`writing_recovery` 兜底，计算与导出尚无恢复。

改造：`jobs(id, project_id, kind, status, payload_json, started_at, finished_at, error_json)` +
单消费进程轮询；事件走 outbox 表或 SSE 读取 job 状态。单机阶段可先只做 job 表，总线仍内存，
但把「任务」与「进程」解耦。

### B5 前端状态拆分

现状：`useWorkspace.ts` 一个 hook 管 8 类实体 + SSE 分发，已接近复杂度上限；加 calc 会突破。

改造：按域拆 `useMaterials / useParams / useCalc / useChapters`，共享一个轻量 store
（`useSyncExternalStore`，不引 Redux）；SSE 分发下沉到 store 层，各域只订阅自己的切片。

## 4 P2：单机工具阶段可接受，但应写入非目标

| # | 问题 | 处理 |
|---|---|---|
| C1 | 无鉴权、无操作者身份 | **已被 D45 上调至本轮**（原 P2 作废）：最小密码登录 + `users` 表 + 签名 Cookie + 编制者/总工两档；三类动作（参数确认/计算签核/数据集锁定）服务端硬校验角色，actor 一律服务端取、`user_id+display_name` 快照落库，存量记录标 `legacy`。修订 D26 |
| C2 | 单库容纳全部项目 | 207 基塔 + 260 页量级下写锁明显；提前定「单项目一库」或归档策略 |
| C3 | 长任务无队列 | 与 B4 合并；计算/导出需要与写作同级的恢复能力 |

## 5 迁移顺序（与计算书批次合并）

> **对齐更新（2027-01-02）**：迁移编号已被实际占用——`003_calc.sql`、`004_m4_calc.sql`（confirmed_by/at）
> 已随 M4-1 合并，`user_version` 现为 4，**下文批次从 005 起编**；不得在已应用文件前插号
> （user_version=有序索引机制会静默跳过）。批次 A 第 5 项（A6 工具网关）已按 **D42 移出本轮**；
> 原批次 D 的 actor 身份（C1）按 **D45 提前至本轮**。计算 P0（M4-1）与 SSE 契约门（M4-2）已合并，
> 不再列待办。

### 批次 A（与计算书同批，一次或多次迁移，自 005 起）

0. `documents` + `procedures` 实体，stage 下移（A5/D36 + A3/D43 + B1/D40）——**最先做**；
1. `param_versions` + `param_items.data_type` + 层级判别列（A2/D37，本期仅加列、类型校验后续）；
2. `chapter_refs`（A4/D44，ref_type 本期 {param,calc,image}）+ 正文占位符校验；
3. `derive_stage` 唯一写入 + 对账测试（A3/D43）；
4. `services/document/blocks.py` + 渲染器接口（A1/D46），计算书导出先走 blocks；
5. `users` 表 + `/api/auth/*` + actor 贯穿（C1/D45，原批次 D 提前）。

~~6. `tool_providers` / `tool_calls` + 网关（A6）~~ → **推迟**（D42），不进本轮任何批次。

理由：批次 A 各项都是「计算书与多方案落地必须有」的前置；A5 最靠前，因为计算书、阶段、章节都要挂到
document 上，先做其余等于建在错误层级。A1–A4 的**正确性前置修复已提前完成**（calc 引擎/runner P0 修
M4-1、SSE 契约 M4-2），后续是在正确地基上加实体，不是推倒重来。

回滚策略：均为新增表/列与派生函数，`stage` 保留旧列，可逐项关闭。

验收：一个标段内两份不同工法方案并行推进；计算书按 A1 渲染出正文引用 + 附件1；
改参数能端到端触发 calc/章节 stale；既有全量测试共存（当前 535 项）+ SSE 契约门全绿。

### 批次 B（计算书完成后）

6. 知识包 manifest 与项目锁版本（B2）；
7. `procedures` 的工法覆盖层细化（骨架差异、算法集差异）。

### 批次 C（前端与契约）

7. OpenAPI 生成类型（B3）；
8. `useWorkspace` 按域拆分（B5）。

### 批次 D（上线形态相关）

9. job 表与单消费（B4/C3）；
10. 分库/归档（C2）。

（原「actor 身份」项已按 D45 提前至批次 A。）

## 6 与既有决策记录的关系

本评审不推翻 `docs/decisions.md` 与 M1–M3 设计中的裁决（D15 存储、A10 stale、§7 前端形态等），
只提出**模型扩展**：参数由「键值」扩为「带版本快照」、阶段由「权威字段」降为「派生视图」、
引用由「JSON」扩为「关系表」、文档由「章节直出」扩为「blocks 装配」。
四项都保持接口字段兼容，属于渐进改造，不做一次性重构。

## 7 待定

~~参数版本粒度：项目级（一次确认一版）还是分组级（工程/塔型/机具分别确认）？~~ → **D37 已裁**：层级×方案级，不做分组级（分组级待工法实体化后再议）。
- blocks 模型是否需要「交叉引用编号」原语（正文「见附件1 第 n 项」由装配期分配）——占位符替换归 D44/D46，编号原语仍未裁；
~~知识包版本锁定后，升级是否允许「仅对未确认章节生效」~~ → **D47 已裁**：显式换版经 stale 传递闭包计算影响面，已 confirmed 且未受影响的章节自然不动；
- 分库策略在「单项目 207 基塔」量级下的实测阈值（需压测后定）。
