# 计算书子系统设计（M4 切片 1）

> 定位：计算书不是导出附件，而是**写作的输入**。方案正文在写作阶段引用已确认的计算结论，
> 导出时按已生成内容装配，正文与附件1 使用同一批数值快照，不存在两套数。
>
> 归属：计算书挂在**方案（document）**下，每个方案各自一份；条目集由该方案的工法模板
> （`procedures.algorithm_keys`）决定，不同工法算的内容不同。需求基线见 `requirements.md`。
>
> **对齐状态（2027-01-02）**：本文已按 [requirements.md](requirements.md) 与
> [decisions.md](decisions.md) D39/D41/D42/D44/D46/D47 复核；**M4-1 已合并**引擎数值逃逸修复、
> 注册表校准与 runner 签核链修复（本文相应处标注「已实现」）；**未实现部分**（API 端点、document_id
> 下沉、`ParamSpec.source` 绑定、极值取值）在文首「现状/目标」标注下推进，冲突以 D 编号为准。

## 0 修订说明（按需求基线 v1 回改）

| 变更 | 原设计 | 现设计 |
|---|---|---|
| 归属 | 挂 project | 挂 document（每方案一份，`project_id` 仅作查询冗余） |
| 条目集 | 固定 12 条 | 由工法模板决定：抱杆 9 项、吊车为工况表+支腿反力+地基承载力、混合取并集 |
| 输入取值 | 默认值 + 人工填写 | 默认值 / 数据集极值 / 上游计算 / 人工指定，四类来源均需留痕 |
| 确认 | 仅 status | 增加确认人、确认时间、版本（写库留痕） |
| 数据来源 | 仅文件导入 | 文件导入（模型结构化）+ 外部工具取数，两条通道（**工具通道本轮推迟，仅预留出处枚举——D42**） |

## 1 目标与非目标

目标：

- 施工计算类参数只能由**具名算法 + 已确认输入**产出，禁止手工填值；
- 每次计算产出可复算的四件套：符号式、代入式、结果、判定结论；
- 计算结论进入写作上下文，正文数值受**确定性校验**约束；
- 计算、参数、章节三者联动失效（stale），导出门禁拦截不一致；
- 全程留痕：算法版本、输入快照、执行历史、签核记录。

非目标（本期不做）：

- 不引入 sympy 等符号计算库（安全与展示理由见 §3.2）；
- 不做量纲自动推导（仅记录单位字符串并做显式校验）；
- 不做反解（给定安全系数反求允许吊重）——留作后续；
- 不做附图自动绘制。

## 2 术语

| 术语 | 含义 |
|---|---|
| 算法 | 具名公式定义（`key@version`），含输入契约、判定规则、出处 |
| 计算项 | 项目内的算法实例（`calc_items`），持有已确认输入 |
| 执行 | 一次求值，产出 `calc_runs` 一行快照 |
| 派生值 | 由计算项产出、供正文与其他算法引用的数值 |
| 数值不一致 | 正文数值与引用快照超出容差 |

## 3 表达式引擎

### 3.1 能力与约束

- 只允许：数值常量、参数名、`+ - * / **`、`min/max/sqrt/abs`、`sin/cos/tan`；
- 三角函数入参为**度**（与计算书写法一致），内部转弧度；
- 拒绝：属性访问、下标、lambda、推导式、赋值、字符串、未知函数；
- 指数上限 8、除零报错、缺参数报错，均返回结构化错误码。
- **数值逃逸防护（M4-1 已实现）**：结果非有限（溢出/NaN/Inf）、零的负次幂、负底数的非整数次幂、
  函数定义域错误（如 `sqrt(-1)`）一律转 `ExprError`（HTTP 层为结构化 4xx，不再 500）；
  一元正号 `+x` 代入式与 LaTeX 渲染补 `+` 前缀（原漏符号）。

### 3.2 为什么不用 sympy（PoC 实测结论）

| 维度 | 受限 AST | sympy |
|---|---|---|
| 安全 | 白名单，天然拒绝 `__import__` | `parse_expr("__import__('os').system(...)")` 实测**执行成功** |
| 展示 | 代入式保留 `cos(60/2)°`、`(l+h)` 等推导痕迹 | 化简为 `cos(0.1667π)`、`45.83√2`，丢失过程 |
| 成本 | 0 依赖，约 0.08ms/次 | +50MB，约 1.47ms/次 |

### 3.3 输出

一次求值同时产出：`value`、`unit`、`substituted`（纯文本代入式）、
`latex`（代入 LaTeX）、`latex_symbolic`（符号 LaTeX）、`checks[]`（判定）。
另需 `plain` 符号式（Unicode，如 `F = k1·G / (2·cos(θ/2))`）供前端显示，LaTeX 仅用于 docx。
（**现状**：`plain` 渲染器未实现，前端暂以 `latex_symbolic`/注册表 `note` 显示；归后续切片。）

### 3.4 渲染规则

- LaTeX 按运算优先级补括号：`(l+h)` 作为乘数必须 `\left(l + h\right)`；
- 符号名映射希腊字母（`alpha/theta/theta1/theta2/psi/rho`）；
- 代入式默认保留结构与括号（可读优先于简洁）。

## 4 算法库

12 条，取自《攀西特高压…落地双摇臂抱杆组塔专项施工方案》附件1。6 条 `ready`、6 条 `draft`。

**条目集由工法决定**：`procedures(key).algorithm_keys` 声明本工法需要哪些算法，创建方案时
按该清单生成计算项。抱杆方案取下表 9 项；纯吊车方案不含抱杆类，替换为「吊装工况表
（幅度–额定起重量–实际吊重）」「支腿反力」「地基承载力」；混合方案取并集并增「分工界面」说明。
下表为抱杆方案的首批清单。

| key | 标题 | 状态 | 出处 |
|---|---|---|---|
| `lifting_rope_single` | 吊点绳·单根双点吊主材 | ready | 附件1-1（p158） |
| `lifting_rope_double` | 吊点绳·两根四点吊横担 | ready | 附件1-1（p158） |
| `rope_break_required` | 四点吊·所需破断力 | ready | 附件1-1（p158） |
| `guy_wire_temp` | 临时拉线受力 | ready | 附件1-4（p160） |
| `anchor_volume` | 地锚·土重体积 V | ready | 附件1-5 式2（p160） |
| `anchor_capacity` | 地锚·容许抗拔力 P | ready（口径待核） | 附件1-5 式1（p160） |
| `traction_force` | 牵引设备受力 | draft | 附件1-3（p159） |
| `yao_ring_guy` | 腰环拉线受力 | draft | 附件1-2（p159） |
| `boom_arm_guy` | 摇臂下支座拉线 | draft | 附件1-6（p161） |
| `mast_guy` | 抱杆套架拉线 | draft | 附件1-7（p161） |
| `hoist_rope` | 起吊磨绳安全系数 | draft | 附件1-8（p162） |
| `luffing_rope` | 变幅绳安全系数 | draft | 附件1-9（p162） |

复算校准（与方案原文对照）：

| 算法 | 本期结果 | 方案原文 |
|---|---|---|
| 单根双点吊 | 34.641 kN | 34.6 kN |
| 两根四点吊 | 41.569 kN，K=5.725 | 41.5 kN，K=5.7 |
| 四点吊破断力 | 119.63 kN | 119.744 kN |
| 临时拉线 | 18.27 kN，K=4.65 | 18.27 kN，K=4.65 |
| 地锚 V / P | 11.6917 m³ / 64.82 kN | 表列 62.44 kN（差 3.8%） |

`draft` 语义：公式口径未定，只展示「公式待补 + 出处」，不提供计算入口。
`anchor_capacity` 的 3.8% 差异必须在 UI 与文档中显式声明为「口径待总工确认」。

**注册表校准（M4-1 已实现，D39/D41）**：

- `guy_wire_temp` 默认 `Tb` 由 102 改 **85 kN**（原文口径），默认输入即可复现方案 K=4.65（测试锚定）；
- `anchor_capacity` 判定改为 **`value - demand ≥ 0`** 且 `demand` 是显式输入参数——
  判定引用的数值必须是绑定输入、禁止硬编码进 limit（修原 `limit=17.66` 写死缺陷）；
- `seed_items` **只 seed `ready` 6 项**（D41），`draft` 不进默认集、总工补口径后显式纳入；
- 每条算法待增显式 `version` 字段（D47：改公式必须手动 bump，run 快照钉 `algorithm_version`，
  registry 改动不自动 stale 历史）——**未实现**，随 D39 输入契约切片一起做。

## 5 数据模型

> **现状/目标**：已合并的是 `003_calc.sql` + `004_m4_calc.sql`（user_version 现为 4），
> 按 **project 作用域**建表且**无 `document_id`**；`004` 已补 `confirmed_by/confirmed_at`（D41 签核留痕）。
> 下列 DDL 是 **D36/D41 目标形态**：`document_id` 下沉、`calc_runs` 增 `param_version`/`dataset_version`
> （run 钉版本，答「出稿用哪版」）**均未迁移**，随 M4 实体切片自 `005` 起补。
> `chapters` 引用列按 D44 改以 **`chapter_refs` 关系表为真相源**，`calc_refs_json` 降级为展示缓存。

```sql
CREATE TABLE calc_items (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,  -- 查询冗余
  algorithm_key TEXT NOT NULL, title TEXT NOT NULL, order_index INTEGER NOT NULL,
  inputs_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','stale','computed','confirmed','failed')),
  latest_run_id TEXT, note TEXT NOT NULL DEFAULT '',
  confirmed_by TEXT, confirmed_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE (project_id, algorithm_key)
);

CREATE TABLE calc_runs (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES calc_items(id) ON DELETE CASCADE,
  document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  version INTEGER NOT NULL, inputs_json TEXT NOT NULL,
  value REAL NOT NULL, unit TEXT NOT NULL DEFAULT '',
  substituted TEXT NOT NULL DEFAULT '', latex TEXT NOT NULL DEFAULT '',
  latex_symbolic TEXT NOT NULL DEFAULT '',
  checks_json TEXT NOT NULL DEFAULT '[]', passed INTEGER NOT NULL DEFAULT 0,
  engine TEXT NOT NULL DEFAULT 'ast@1', created_at TEXT NOT NULL,
  UNIQUE (item_id, version)
);
```

`chapters` 增列：`calc_refs_json`（`[{"key": "...", "version": 2}]`）。

运行记录（`writing_runs.kind`）增加 `calc`，供 SSE 广播进度。

### 5.1 输入来源与极值取值

计算书取值一律按**最不利工况**（最重塔型、最大抱杆高度、容许范围最不利角度）。
每个输入必须记录来源，界面能回答「取自哪里、为何最不利」：

| 来源 | 说明 | 留痕字段 |
|---|---|---|
| `default` | 注册表默认值 | 无 |
| `dataset_extreme` | 从已锁定数据集取极值 | `dataset_id / dataset_version / field / extreme(max\|min) / row_ref` |
| `upstream` | 上游计算项结果 | `ref_key / ref_version` |
| `manual` | 总工人工指定 | `by / at / reason` |

约束：

- `dataset_extreme` 只允许引用**已锁定**的数据集版本，未锁定数据不得进入计算；
- 各列独立取极值得到的组合可能不对应单一塔号，界面必须提示
  「该组合不对应单一塔号」，允许总工改为 `manual` 组合并填理由；
- 来源或取值变化一律视为输入变化：产生新 run、下游 stale、引用章节 stale。

## 6 状态机与联动

```
pending ──run──▶ computed ──confirm──▶ confirmed
   │                │
   │                └──上游重算──▶ stale ──run──▶ computed
   └──缺输入 / 公式待补 / 表达式错──▶ failed
```

联动链：

```
参数确认 vN ──▶ 计算项 computed ──▶ 总工确认 ──▶ 章节引用 ──▶ 导出
     │                 ▲
     └──参数变更 vN+1──▶ 相关计算项 stale ──重算──┘
                                    └──▶ 引用它的章节 stale（复用 A10 横幅）
```

引用它的章节在计算项版本变化后必须重算摘要并标 stale，理由字段增加 `calc` 维度
（`{"kind": "calc", "key": "...", "old_version": 2, "new_version": 3}`）。

**签核链实现状态（D41，M4-1 已合并）**：

- **重算不保留签核**：任何新 run 落 `computed` 并清空 `confirmed_by/at`——签核只对应**当前** run；
- `compute_all`（全部计算）只跑 `pending/stale/failed`，**跳过 `confirmed`/`computed`** 计入 `skipped`，
  单项显式重算不受此限；`draft` 项默认不在集内，显式纳入报 `formula_pending`；
- 上游结果注入仅接受 `computed/confirmed` 状态的 upstream 最新 run（stale/failed/pending 不当真值）；
- 下游 stale 走**传递闭包**（A→B→C 全标，非一跳）；
- `add_run + 更新本项 + 标脏下游` 单事务原子（同步函数一次 `to_thread`，显式 BEGIN/COMMIT/ROLLBACK），
  `calc_runs.version` 单语句 `MAX+1` 原子取号；
- **不设「整本计算书定稿」动作**：导出门禁直接判定「被正文引用项全部 confirmed 且 passed」。

**未实现**：章节联动 stale 的 `calc` 维度（`chapter_refs` 反查）、run 钉 `param_version`/`dataset_version`、
按依赖自动触发「引用章节重算摘要」——依赖 A4/D44 关系表与 documents 实体，归后续切片。

## 7 写作集成

### 7.1 上下文注入

`assemble_writing_context` 增加第 7 块 `calc_block`（上限约 1500 字），内容为该章
`calc_refs` 对应计算项的最新快照：

```
【本章可用计算结论】（数值只能原样引用，不得自行计算或改写）
1. 吊点绳·两根四点吊横担（kN）
   公式 F = k1·k2·G / (4cos(θ2/2)cos(θ1/2))
   代入 (1.2×1.2×50) ÷ (4×cos60°×cos30°) = 41.57 kN
   结论 选 Φ22 钢丝绳（破断 238kN），安全系数 5.7 ≥ 4，满足要求
```

### 7.2 一致性校验（三层）

1. 评审轮：增加「数值一致性」维度，比对正文数字与清单；
2. 确定性扫描：提取正文带单位数值，与引用项 `value/inputs/checks` 比对——
   **D44 后定位降级为兜底校验**（防漏写占位、改值后残留旧数），不再是引用识别主通道；
3. 导出门禁：任一章节存在 `number_mismatch` 或引用版本落后 → 阻断导出（版本比对读 `chapter_refs`）。

容差（已裁决）：相对误差 ≤ 1% **或** 绝对差 ≤ 该值末位一个单位，取宽判定一致；
例如 `34.6` 与 `34.641` 判一致，`41.5` 与 `34.6` 判不一致。

### 7.3 引用写法（已裁决 → 被 D44 收紧）

~~正文允许写占位 `{{calc:anchor_capacity}}`，也可用自然语言描述~~ —— **D44 修订**：
凡引用计算结论/参数值的数值，正文**必须**写占位符 `{{calc:key}}` / `{{param:name}}`
（写作提示词硬约束 + 章节保存时确定性校验：calc_block 清单内数值出现却未用占位 → 警示）；
自然语言只允许非数值性描述。导出时占位替换为「附件1 第 n 项」并锁定 `ref_version`。
理由：附件1 清单、版本文禁、stale 传播都依赖确定性引用清单，模型从自然语言反推引用不可靠。

## 8 API

> **实现状态**：本节 7 端点**均未实现**——runner 目前仅服务层同步调用（`services/calc/runner.py`），
> 无 `api/calc.py` 路由；`confirm` 落地时按 D45 **服务端硬校验角色=总工**、actor 服务端取
> （禁止请求体传名字）；documents 实体落地后（D36）路径迁至
> `/api/projects/{pid}/documents/{did}/calc/...`，旧路径保留一层转发。
> 响应中的 `expr_plain` 依赖未实现的 `plain` 渲染器（§3.3），首版可先返回空串。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects/{pid}/calc` | 全量：`items[]` + `summary` |
| POST | `/api/projects/{pid}/calc/init` | 按算法库生成（幂等） |
| POST | `/api/projects/{pid}/calc/{id}/run` | 执行单项 |
| POST | `/api/projects/{pid}/calc/run-all` | 按依赖序整体执行 |
| PATCH | `/api/projects/{pid}/calc/{id}` | 改输入（仅非 confirmed 可改） |
| POST | `/api/projects/{pid}/calc/{id}/confirm` | 总工签核 |
| GET | `/api/projects/{pid}/calc/{id}/runs` | 执行历史 |

错误码：`calc_item_not_found`、`calc_inputs_missing`、`algorithm_incomplete`、
`calc_expression_error`、`calc_not_confirmed`、`calc_number_mismatch`。

单项响应字段：`id / algorithm_key / title / status / unit / source / algorithm_status /
expr_plain / expr_latex / inputs_spec[{name,label,unit,default,param}] / depends_on /
ref_chapters[] / run{version,value,unit,substituted,latex,checks,inputs,created_at}`。

## 9 前端

### 9.1 导航

左栏阶段索引扩为六步：`01 资料 · 02 参数 · 03 计算 · 04 大纲 · 05 写作 · 06 导出`。
`03` 显示 `已算 n/m` 与未通过数（朱红点）。

### 9.2 阶段面板（calc_pending）

- 顶部：`[全部计算]` `[仅重算失效项]`，右侧汇总 `已算 6/12 · 未通过 1`；
- 列表项：状态点（通过/待算/公式待补/未通过）、标题、结果值、判定徽标；
- 缺依赖显示「等待上游 · 地锚·土重体积 V」；
- 底部列出未通过项与原因。

### 9.3 右栏「计算书」视图

每项一张卡，四段：

1. 头部：序号、标题、状态徽标、出处（`附件1-5 式1（p160）`）；
2. 符号式（等宽排版，`P = 0.0098·ρ·V·sinα / K`）；
3. 输入表：参数 / 取值 / 单位 / 来源（参数·已确认 / 上游·v2 / 默认）；
4. 代入式、结果、判定结论；未通过时朱红左侧色轨 + 警示。

操作：`重算` `改输入` `确认`；`draft` 项只显示「公式待补 · 出处」，无计算入口。

### 9.4 与其它视图的联动

- 章节卡片：`CALC ×2` 徽标，展开可见引用项与版本；写作前可预览「本章可用数值」；
- 参数页：派生参数行标 `ƒ`，点击跳对应计算项；参数变更后顶部出现「3 项计算需重算」；
- 计算项卡：显示「被 4 章引用」，已确认项禁止直接改值（须先重算并使章节 stale）；
- 导出条：门禁明细（`2 项数值不一致，阻止导出`），可点击定位章节。

### 9.5 前端公式显示

不引入 KaTeX：后端返回 `expr_plain` 与 `substituted`，用等宽字体排版，与「工程图纸」气质一致；
LaTeX 仅用于 docx 导出。

## 10 导出

```
封面 → 目录 → 正文（已确认 content_md）→ 附件1 计算书 → 附表 → 其它附件
```

- 附件1 只列**被正文引用**的 `confirmed` 且 `passed` 项（已裁决；「被引用」按 D44 读 `chapter_refs`）；
- 每项：编号、标题、符号式、输入表、代入式、结果、判定、出处；
- 正文与附件数值来自同一 `calc_runs` 记录（D46：正文引用位与附件1 为**同一 formula block 的两处呈现**，数值同源由数据结构保证）；
- 公式呈现按 **D46**：LaTeX→MathML→OMML 纯 Python 链转 Word 原生公式，单项失败降级规范文本并在导出报告留痕；
- 未通过或 draft 项不导出，列入文末待办并阻断导出（可「忽略并导出」留痕）。

## 11 分片与验收

> **进度对齐（2027-01-02）**：片 1 引擎已合并（含 M4-1 数值逃逸/UAdd 修复；`plain` 渲染未做）；
> 片 2 算法库 12 条已合并（6 ready + 6 draft，含 M4-1 校准；`procedures.algorithm_keys` 未做）；
> 片 3 **部分完成**——`003/004` 迁移（project 作用域 + confirmed_by/at）、runner 四缺陷修复（单事务/
> 上游状态/传递闭包/run-all 跳过）已合并，document_id 下沉与来源字段未做；片 0/4/5/6/7/8 未开始。
> 迁移自 **005** 起编（003 归 calc、004 归签核列，不可前插）。

| 片 | 内容 | 验收 | 状态 |
|---|---|---|---|
| 0 | 前置：`documents` 实体 + stage 下移 + 计算项挂方案 | 一个标段可建多个方案，各自计算书互不影响 | 待做（architecture-review 批次 A-0） |
| 1 | 引擎 + `plain` 渲染 | 5 条公式数值与方案一致；拒绝 `__import__`；LaTeX 括号快照 | 引擎已合并，`plain` 待补 |
| 2 | 算法库 12 条 + `procedures.algorithm_keys` | 每条有出处与 note；ready 全部可复算；工法切换改变条目集 | 算法库已合并，工法引用待做 |
| 3 | 迁移 003（document_id、来源字段、confirm 字段）+ repo + runner | 依赖注入、版本递增、stale 联动、错误码 | P0 修复已合并（M4-1），实体下沉待做 |
| 4 | 极值取值：数据集锁定 + `dataset_extreme` 取值与依据 | 未锁定数据集被拒绝；组合提示生效 | 待做（依赖 D38 数据集） |
| 5 | API 7 端点 | 错误码、幂等、门禁 | 待做 |
| 6 | 写作集成：`calc_block` + 评审维度 + 确定性扫描 | 数值不一致被拦下 | 待做（引用主通道按 D44 占位符） |
| 7 | 前端计算书视图 + 六步导航 | 四类状态、改输入重算、门禁提示 | 待做 |
| 8 | docx 附件1 + 占位替换 + 模板样式 | 未通过项被拦截；正文与附件同源；横向节生效 | 待做（渲染面按 D46 blocks） |

## 12 已裁决事项

（对应决策记录编号见括号，权威文本以 decisions.md 为准。）

1. 计算书为写作输入，非导出附件（D41 硬闸门：进大纲前被引用项须全 confirmed）；
2. 引擎用受限 AST 白名单，不引 sympy（§3.2 PoC）；
3. 数值容差：相对 1% 或末位一个单位，取宽（§7.2）；
4. 附件1 只列被正文引用项（D41 不设整本定稿、D44 引用读 chapter_refs）；
5. ~~引用支持占位 `{{calc:key}}`，兼容自然语言~~ → **被 D44 收紧**：数值引用必须占位符，自然语言仅非数值描述，扫描降为兜底；
6. 人工只能改输入或算法口径，不能直接改计算值；口径差异（如地锚 3.8%）必须留痕声明（D39 `manual` 采用值承载）；
7. 签核链：重算不保留签核、逐项签、run 钉版本、传递闭包 stale、单事务（D41，M4-1 已实现）；
8. 外部工具通道整体推迟，仅预留出处枚举（D42）；
9. 算法显式 version、registry 改动不自动 stale 历史（D47）。

## 13 遗留风险

- 6 条 draft 算法公式待总工补全，期间计算书不完整；
- 地锚式1 与方案表的 3.8% 差异需确认（单位/系数/α 位置）；
- 数值扫描对「≈ / 约 / 取整表述」的识别需要规则沉淀，可能误报；
- 章节与计算项的绑定若完全依赖人工维护，易漏（需大纲/skill 声明兜底）。
