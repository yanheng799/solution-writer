# 决策记录

> 来源：2026-12-28 两轮 grill-me 需求拷问。**本文件是项目决策的权威记录**，README 仅保留概览链接。
> 状态说明：除非标注「已推翻 / 被修订」，以下决策均已确认。

## 决策索引

| ID | 维度 | 决策 | 状态 |
|----|------|------|------|
| D1 | 产品定位 | 技术解决方案文档写作智能体 | 确认 |
| D2 | 交互模式 | 分阶段人机协作 | 确认 |
| D3 | 章节生成 | 串行逐章 + 每章确认 | 确认 |
| D4 | 前端形态 | 自研前端（不用 Streamlit/Gradio/Studio） | 确认 |
| D5 | 前端技术栈 | React 18 + Vite + Ant Design | 确认 |
| D6 | 右栏编辑能力 | 可编辑 + 渲染切换 | 确认 |
| D7 | 图片处理 | 点击替换，导出 docx 嵌入 | 确认 |
| D8 | 智能体架构 | 三角色流水线 | 确认 |
| D9 | 检索机制 | SQLite FTS5 trigram 关键词检索（确定性场景）；写作检索改用文件工具（D27） | 被修订（D27） |
| D10 | 文档解析 | MinerU 精准解析 API（v4 + Token） | 确认 |
| D11 | 模板机制 | 用户历史方案为主，结构 + 风格参考 | 确认 |
| D12 | 方案参数 | 独立前置确认步骤 | 确认 |
| D13 | 记忆体系 | 自研经验条目库 | 确认 |
| D14 | 存储格式 | Markdown 中间态 + docx 导出 | 确认 |
| D15 | 持久化 | SQLite 单库 + 磁盘文件 | 确认 |
| D16 | 前后端通信 | SSE | 确认 |
| D17 | 后端框架 | FastAPI + AgentScope SDK 2.x | 确认 |
| D18 | 模型后端 | DashScope 通义千问 | 确认 |
| D19 | 仓库布局 | 同仓库双目录 | 确认 |
| D20 | 包管理 | uv + pyproject.toml，Python ≥ 3.11 | 确认 |
| D21 | 实现节奏 | 后端纵向切片 M1 → M2 → M3 | 确认 |
| D22 | 初版检索决策 | MVP 无 RAG，参考文件直接注入 | 已推翻（被 D9 取代） |
| D23 | 初版模板决策 | 内置默认模板可选 + 自由起草 | 被修订（D11 为主） |
| D24 | 「需求」实体 | 「需求」不是独立实体；项目=写作目标+资料集（单文档义被 D36 修订为标段） | 被修订（D36） |
| D25 | 图片使用范围 | 资料图片可用于正文，用户可上传替换任意正文图片 | 确认（扩展 D7 范围） |
| D26 | 并发与部署假设 | 单用户本地无鉴权，项目级任务互斥 | 确认 |
| D27 | 检索分工 | 写作检索用自带文件工具；FTS5 ranked 检索留给确定性场景 | 确认（修订 D9） |
| D28 | 参数检索通道 | 参数候选抽取的检索工具可配置：`ranked`（默认）/ `agentic`（须配 `locate_chunk`）/ `both` | 确认（修订 D27 实施口径） |
| D29 | 参数清单 | 分组键 `(规范名, 单位)`；冲突组全留不占额度；候选上限 60；确认不允许残留 candidate | 确认 |
| D30 | 大纲与章节摘要 | 大纲 Markdown 为唯一真相、确认解析为章节；章节摘要独立生成 + hash + rollup 压缩 | 确认 |
| D31 | 每章上下文预算 | 输入约 12k 分块预算；不含上一章结尾原文；检索证据不预注入 | 确认 |
| D32 | 评审与续写 | 每版正文评审 1 次、自动重写 ≤2、自动续写 ≤2；issues 照常交付 | 确认 |
| D33 | 经验条目提炼与召回 | 每章确认后 ≤1 次按动作分流提炼；归一化去重 + ≤1 次批量合并；召回 top-5/≤600 字；global 限流 | 确认（细化 D13） |
| D34 | 参数变更联动 | 仅「confirmed 且正文含该参数名或旧值」的章节转 `stale`；regenerate / recheck 解除 | 确认 |
| D35 | 写作并发与恢复 | 解析与写作共用项目锁；同项目串行；重启后非终态转 `failed(interrupted)` 不自动重跑 | 确认（细化 D26） |
| D36 | 标段→多方案实体边界 | project=标段（容器），新增 document=方案（成文单元）；资料/数据集/标段参数标段级共享，其余下沉方案级 | 确认（修订 D24） |
| D37 | 参数两层模型与版本化 | 单表 param_items 加 document_id 判别层级；param_versions 按「层级×方案」粒度，两层均总工确认留痕；data_type 本期仅加列 | 确认（重述 A2） |
| D38 | 数据集=需求驱动/格式无关/模型学习抽取 | 不预设输入格式，入数 agent 学格式抽「需求指定数据点」；需求由工法算法输入导出；标段级统一锁定事实库+逐字段出处；补 xlsx/csv 直读 | 确认 |
| D39 | 计算输入来源契约与极值取值 | 输入标 `source∈{param,dataset_extreme,upstream,manual}`+绑定+逐输入留痕；判定禁硬编码；极值默认各列独立包络+跨塔提示+人工改判；支持方案级塔位过滤（默认全标段） | 确认（修 calc runner） |
| D40 | 工法=全局版本化知识包 | 所有标段共享同一份工法（锁版可审计），方案绑定 procedure_key@version；工法定算法集/写作规范/数据需求；**附表/附件清单改由方案模板 docx 决定**；混合=预置工法单 key | 确认（B1，经 D38 上调） |
| D41 | 计算书实例化与签核链 | 建方案按工法算法集 seed 方案级计算项（仅 ready）；重算不保留签核、run 钉版本、逐项签、不设整本定稿；stale 传递闭包+单事务（修 runner 四缺陷） | 确认 |
| D42 | 外部工具通道推迟 + 数据冲突策略 | 工具取数本轮整体不做（协议/对接未定），仅预留出处枚举；数据冲突人工裁决不静默覆盖，明显错误由规则+大模型自动识别标注 | 确认（§5.7 延期） |
| D43 | 阶段机下移方案 + 派生唯一写入 | 方案级五值阶段机（无资料阶段，标段只作资源充足性提示）；`derive_stage` 纯函数为唯一写入者、存量列为门禁唯一读取源、同事务重算落库+对账测试；进大纲前计算项须全 confirmed（无计算项自动跳过） | 确认（重写 A3） |
| D44 | 引用关系表 + 占位符为引用主通道 | `chapter_refs` 关系表为准、JSON 展示缓存双写；ref_type 本期 {param,calc,image}；计算/参数数值引用**必须占位符**（修订 calc-design §7.3），自然语言扫描降为兜底校验 | 确认（采纳 A4） |
| D45 | 最小身份：密码登录 + 两档角色 | 修订 D26——users 表+签名 Cookie；全员可编，仅参数确认/计算签核/数据锁定硬校验总工角色；actor 服务端取、user_id+名字快照落库；首启引导账号 | 确认（需求 §2，C1 上调） |
| D46 | 装配导出：blocks + 模板底 + OMML + 附表契约 | blocks 为唯一渲染面（四来源）；python-docx 以模板 docx 为样式底、分节横向、TOC 域非假目录；公式 OMML 优先文本兜底；附表清单绑定时解析锁定=导出契约，导出时回填+确定性校验 | 确认（采纳 A1，落实 §5.6） |
| D47 | 知识包锁版语义 + SSE 契约门禁 | 方案钉 procedure@version，升级=总工显式换版并复用 stale 传递闭包，不静默回溯；算法显式 bump version，registry 改动不自动 stale 历史；「前端订阅集⊇后端广播集」测试列为每片验收前置 | 确认（B2 收口） |

## 决策明细

### 产品与交互

**D1 产品定位 — 技术解决方案文档写作智能体**
- 决策：面向客户或内部评审的技术方案（需求分析 / 总体架构 / 技术选型 / 实施计划类）。不做投标标书、立项书、咨询交付方案。
- 影响：文档结构与评审标准按技术方案设计。

**D2 交互模式 — 分阶段人机协作**
- 决策：需求输入 → 大纲生成/确认 → 逐章生成 → 汇总导出，各阶段设人工确认点。不做一键全自动，不做无固定流水线的自由对话。
- 理由：长文档一次性生成质量不可控，分阶段纠偏成本最低。

**D3 章节生成 — 串行逐章 + 每章确认**
- 决策：逐章串行生成（前章内容作为后章上下文），每章先经评审智能体自查修订，再暂停等用户确认（通过 / 意见重写 / 直接编辑）。不并行生成。
- 理由：保证章节衔接与术语一致性；纠偏及时，避免终稿阶段大规模返工。

**D4 前端形态 — 自研前端**
- 决策：不用 Streamlit / Gradio / AgentScope Studio，自研 Web 前端。
- 影响：需要独立的后端 API 层与前端工程。

**D5 前端技术栈 — React 18 + Vite + Ant Design**
- 决策：React 18 + Vite 构建 + Ant Design 组件库。
- 影响：markdown 渲染/编辑、图片上传、SSE 消费均需自建。

**D6 右栏编辑 — 可编辑 + 渲染切换**
- 决策：右栏支持 markdown 渲染视图与编辑模式切换，文本可直接改（改动记入修改记忆），逐章确认操作挂章节卡片。不采用只读预览（小改动体验差），也不在 MVP 采用富文本所见即所得编辑器（工程量大）。

**D7 图片处理 — 点击替换**
- 决策：模板图片按章节提取入库，右栏文档流中图片位置可点击：上传新图替换 / 保留 / 删除；写作时保留图片占位标记；导出 docx 时嵌入最终图片。指令驱动替换（自然语言定位图片）留作后续增强；AI 生成图片不涉及。
- 状态：机制确认；适用范围被 D25 扩展（不再限于模板图片）。

**D24 「需求」实体澄清 — 无独立需求实体**
- 决策：方案文档（如「特高压组塔方案」）依赖项目资料编写；项目 = 写作目标（名称）+ 项目资料集。D2 的「需求输入」即创建项目与上传项目资料；大纲与写作上下文中的「项目需求」由项目名称与项目资料（经检索）承担。不设需求文本字段或需求表；M2 若需更丰富的目标描述（方案类型、客户名等）以项目字段扩展。
- 来源：issue #2 M1 设计裁决，2026-12-28 用户确认（修订设计初稿的「项目需求文本字段」建议）。

**D25 图片使用范围 — 资料图片可用于正文（扩展 D7 适用范围）**
- 决策：项目资料图片可用于方案正文。写作时模型根据检索上下文判断资料图片是否替换模板图片：可则用资料图，否则用模板图（替换判断策略在 M2 提示词设计中定）；生成后用户可点击替换上传新图，修改任意正文图片（不限于模板图片）。M1 数据支撑：图片与切块归属关联、检索返回关联图片元数据。
- 来源：issue #2 M1 设计裁决，2026-12-28 用户确认（修订设计初稿的「资料图片仅可检索不可入正文」建议）。

### 智能体架构

**D8 智能体架构 — 三角色流水线**
- 决策：大纲规划智能体 → 章节写作智能体 → 质检评审智能体。写作与评审智能体通过 AgentScope Toolkit 挂载检索工具，并从经验条目库检索召回注入。不做单智能体、不做五角色完整团队。

**D9 检索机制 — SQLite FTS5 trigram 关键词检索**
- 决策：解析后的 markdown 按段落/小节切块存 SQLite FTS5（trigram 分词支持中文），Toolkit 暴露 search 工具供写作智能体在写作中主动检索。零 embedding 基础设施；后续可升级关键词 + 向量混合检索。
- 推翻了初版决策 D22（无 RAG 直接注入）：需求明确要求写作中主动检索，且资料规模超出一次注入的上下文预算。
- 风险：trigram 中文检索效果需实测，不理想则切 jieba 分词入库（见 roadmap 待定项）。
- 状态：FTS5 机制本身确认；检索通道分工被 D27 修订——写作检索不再走 FTS5 search 工具，FTS5 保留给参数候选提取等确定性场景。trigram 中文效果已实测（2026-12-30，4 份真实文档 613 块 / 30 条查询：top-5 100%、top-3 95%、短词 100%，均达标），**不迁移 jieba**；记录见 [scripts/README_EVAL.md](../scripts/README_EVAL.md)。

**D10 文档解析 — MinerU 精准解析 API**
- 决策：MinerU v4 精准解析 API（Bearer Token 鉴权），输出 zip（markdown + images/ 目录 + middle.json 结构化数据），异步任务轮询。后续可抽象 ParserProvider 接口预留本地部署切换。
- 否决 Agent 轻量 API 的原因：50 页硬限制、禁用表格/公式识别、仅返回单个 markdown（图片提取能力不明确）；本项目资料常超 50 页且模板图片提取是硬需求。

**D11 模板机制 — 用户历史方案为主，结构 + 风格参考**
- 决策：用户上传历史方案作为模板：章节结构作为大纲智能体的主要参考，写作风格/术语/图表用法作为写作智能体的风格锚点；模板正文内容只通过检索工具按需引用，不整段照搬（防旧方案项目特定内容污染新方案）。内置骨架为辅，自由起草路径保留（修订了初版 D23：用户模板成为主路径）。

**D12 方案参数 — 独立前置确认步骤**
- 决策：资料解析完成后、大纲生成前，系统自动检索候选参数生成「参数清单」（名称 / 值 / 单位 / 来源出处），用户逐项确认/修改/补充；确认后作为核心数据注入写作上下文，写作中通过检索工具复核；后期改参数则相关章节标记「待复核」。参数指设备型号/数量/规格、用户规模、带宽、工期、预算等核心数据。不采用边写边确认（打断频繁易遗漏）。

**D13 记忆体系 — 自研经验条目库**
- 决策：三类来源（用户每次修改、优秀方案样例、评审依据总结）统一为「经验条目」模型：类别（写作偏好 / 结构套路 / 评审要点 / 参数惯例）+ 经验描述 + 来源引用 + 被采纳次数；双层范围（项目级修改记忆 + 全局经验库跨项目复用）；LLM 提炼，SQLite 存储，写作/评审智能体通过检索召回注入提示词。与 FTS5 检索同栈，完全可控。
- 不采用 AgentScope 2.0 长期记忆（ReMe/Mem0）：通用记忆模型需适配写作场景且引入外部服务依赖，v2 再评估。

### 数据与集成

**D14 存储格式 — Markdown 中间态 + docx 导出**
- 决策：章节内容以 Markdown 为中间态（含图片引用），成稿后导出 .docx 交付。不直接生成 Word，不仅产 Markdown。

**D15 持久化 — SQLite 单库 + 磁盘文件**
- 决策：方案状态 / 参数 / 章节 / 经验条目 / 检索切块 / 图片元数据存 SQLite 单库；源文件与图片存磁盘 `data/`（gitignored）。存储层以 repository 模式隔离 SQLite 细节。

**D16 前后端通信 — SSE**
- 决策：流式章节输出与进度事件推送走 SSE（单向场景，FastAPI 原生支持）。不采用 WebSocket。

**D17 后端框架 — FastAPI + AgentScope SDK 2.x**
- 决策：FastAPI 暴露 HTTP/SSE API；AgentScope 2.x 作为智能体编排核心（`Agent` / `Toolkit` / `DashScopeChatModel` + `DashScopeCredential`）。不采用 1.0.x / 0.x 旧 API。

**D18 模型后端 — DashScope 通义千问**
- 决策：qwen 系列为主要模型，API Key 走环境变量（`DASHSCOPE_API_KEY`）。配置层预留多模型支持。

### 工程

**D19 仓库布局 — 同仓库双目录**
- 决策：单仓库内 Python 后端（src layout：`src/solution_writer`）+ `frontend/` React 工程 + `docs/` 文档。

**D20 包管理 — uv + pyproject.toml**
- 决策：uv 解析依赖与锁版本（uv.lock），Python ≥ 3.11（现有 venv 3.11.7），hatchling 构建，dev 依赖走 PEP 735 dependency-groups。

**D21 实现节奏 — 后端纵向切片三里程碑**
- 决策：M1 资料摄取链路 → M2 写作主流程 → M3 前端 + 导出，每步可独立验证。不前端优先（交互定型可能受后端能力约束返工），不一次到位（集成风险集中）。详见 [roadmap.md](roadmap.md)。

**D26 并发与部署假设 — 单用户本地，项目级互斥**
- 决策：单用户本地部署（绑定 127.0.0.1、无鉴权）；项目级任务互斥——同一项目同时最多 1 个在途解析（M1）/ 1 条写作流水线（M2），不同项目可并行。API 不设鉴权与乐观锁；SSE 按项目一条事件流；解析/写作互斥用进程内锁实现。
- 来源：issue #2 M1 设计裁决，2026-12-28 用户确认。

**D27 检索分工 — 写作用自带文件工具，FTS5 留给确定性场景（修订 D9 检索通道）**
- 决策：双通道。①写作 / 评审智能体的主动检索走 AgentScope 2.x 自带文件工具（`Grep` / `Read` / `Glob`，`Toolkit` + `LocalBackend` 绑定项目目录），直接对解析后的 markdown 全文做 agentic 检索，不做分块；依赖 `agentscope[tools]` extra 带入 ripgrep（Windows 实测中文可用）。②参数候选提取（D12）等确定性检索场景保留分块 + FTS5 trigram ranked 检索（bm25 排序 + citation 溯源，REST 端点 + 自研薄工具）。两通道同源（同一批解析产物）。
- 理由：写作场景检索意图灵活，agentic 检索（换词重查、读上下文）自然契合且免去分块粒度调优；参数提取是流水线批量作业，需要确定性 ranked 结果与结构化出处。单用户本地数据量（几十 MB/项目）下 rg 全扫毫秒级，无需索引。
- 来源：2026-12-28 用户决策（混合方案）。

### M2 写作主流程

> 以下 8 条于 2026-12-31 逐项裁决确认，详细设计见 [m2-design.md](m2-design.md)。

**D28 参数检索通道 — 工具可配置，agentic 须带确定性锚定（修订 D27 实施口径）**
- 决策：参数候选抽取的检索工具由 `SOLUTION_WRITER_PARAM_RETRIEVAL` 配置：`ranked`（默认，FTS5 ranked 检索，复用 M1 `search_project`）、`agentic`（Grep/Read/Glob 直查 markdown，但**必须**同时提供确定性工具 `locate_chunk(file, line)`：行号→字符偏移→反查 `chunks.char_start/char_end` 覆盖的块→citation）、`both`（A/B 对照）。两条通道产出同构 citation，溯源（D12）不因通道弱化。
- 评测：`scripts/eval_params.py` 用同一语料 + 人工参数标注表跑 A/B，达标后（建议 recall ≥0.80 / precision ≥0.70）才考虑切换默认值。
- 否决：agentic 模式让模型自造引用串（引用不可校验）。
- 来源：2026-12-31 用户裁决。

**D29 参数清单 — 粒度、截断与确认规则**
- 决策：分组键 `(规范名, 单位)`；同键同值合并并累加 `occurrences`；同名不同值全部保留为冲突组且**不占** 60 条候选截断额度；同一表头下重复记录 >10 行的同构表格不逐行抽参，只抽「列名 + 取值域 + 引用块」一条；清单按名称字典序返回、同名相邻。
- 确认：不允许残留 `candidate`（否则 409）；提供一键全部采纳；`rejected` 保留并在后续抽取中抑制同名同值；0 参数须显式确认；用户新增项固定 `modified` + `source=user`；写作只注入 `confirmed`/`modified`。
- 来源：2026-12-31 用户裁决。

**D30 大纲与章节摘要 — Markdown 唯一真相、摘要独立生成**
- 决策：大纲以 Markdown 为唯一真相（`outlines` 每项目单行，含 `status`/`version`）；`#`–`####` 成层级、`#####` 并入当前章；确认时解析为 `chapters`（同名同序保留正文、新增为 `pending`、删除已 `confirmed` 章返回 409 `outline_conflict`）。
- 摘要：评审修订后、进入 `awaiting_confirm` 前用独立轻量调用生成 ≤300 字结构化摘要（结论/决策/参数/对后续约束），存 `summary` + `summary_source_hash`；用户编辑后确认时 hash 变化则重算，失败不阻断（`summary_stale`）。
- 来源：2026-12-31 用户裁决。

**D31 每章上下文预算与摘要压缩**
- 决策：写作输入约 12k，分块预算——系统+大纲目录 1.5k、本章标题与要点 0.3k、已确认参数（≤20 条）1.5k、前序章节摘要 3.6k、经验 0.6k、工具检索结果约 4.5k；**不含「上一章结尾原文」**；参数按本章标题/要点子串命中优先、不足 8 条补最高频、`rejected` 永不注入；检索证据不预注入（模型自行 Grep/Read）。
- 摘要超预算：调模型二次压缩（只删减合并、不引入新事实、关键数值必须保留），结果缓存到 `chapter_rollups`；某章摘要重算则删除 `upto ≥ 该章` 的缓存；压缩后仍超则硬截断并记日志。
- 来源：2026-12-31 用户裁决。

**D32 评审轮次与失败语义**
- 决策：每版正文只评审 1 次，自动重写 ≤2 次（评审调用 ≤3）；仍有 issues 照常交付 `awaiting_confirm` 并展示；模型异常 → `failed(model_error, retryable)`；`finished_reason=length` 自动续写 ≤2 次，仍截断则 `truncated=true`；生成中重复请求 409 `chapter_busy`，`confirmed` 章 `generate` 返回 409 `chapter_confirmed`；评审记录落 `chapter_reviews(round, issues_json, revised_md, applied)`。
- 来源：2026-12-31 用户裁决。

**D33 经验条目 — 提炼分流、去重合并与召回限流（细化 D13）**
- 决策：每章确认后至多 1 次提炼，按动作分流（意见重写 / 直接编辑 diff / 仅 issues 提炼 review 类 / 无修改无 issues 不提炼）；字段约束 `category ∈ {preference,structure,review,param}`、content ≤120 字、`source ∈ {edit,rewrite,review,template,exemplar}`、`scope ∈ {project,global}`、`adopt_count`；归一化相同 → `adopt_count+1`；关键词重合 ≥70% 且字数差 ≤30% 时每章最多 1 次模型批量合并；召回写作取 preference/structure top-5、评审取 review top-5，注入 ≤600 字；**global 限流启用**（仅 template/exemplar/review 可入全局，且同类别项目级 <3 条时才注入全局）；模板风格锚点在大纲确认后一次性提炼 ≤5 条。
- 来源：2026-12-31 用户裁决。

**D34 参数变更联动 — 章节 stale 与复核**
- 决策：仅当阶段为 `writing`/`completed`、被改项原为 `confirmed`/`modified` 且值/单位/名称变化时，对「`confirmed` 且正文包含该参数名或旧值」的章节置 `stale` 并写 `stale_reasons` JSON；解除路径为 regenerate 或 `POST /chapters/{cid}/recheck`，并提供批量「全部标为已复核」；`params_pending` 阶段改参数不联动。
- 来源：2026-12-31 用户裁决。

**D35 写作并发、锁与重启恢复（细化 D26）**
- 决策：解析与写作共用同一把项目锁（`get_project_lock`）；同项目写作串行、跨项目并行；写作类端点采用「拒绝而非排队」（在途则 409），解析侧保持 M1 排队语义；重启后非终态 `writing_runs` 置 `failed(interrupted, retryable)`，`writing` 状态章节置 `failed(interrupted)` 且保留部分正文（`truncated=1`），不自动重跑。
- 来源：2026-12-31 用户裁决。

### 需求基线对齐（M3/M4）

> 以 [requirements.md](requirements.md)（需求基线 v1，优先级高于实现设计）为锚，grill-with-docs 逐条裁决。术语见 [CONTEXT.md](../CONTEXT.md)。

**D36 标段→多方案实体边界（修订 D24，需求基线 §3/§4）**
- 决策：`project`=标段（容器），新增 `document`=方案（成文单元）。一个标段含 N 份方案，各自独立走「资料/数据集 → 参数确认 → 计算书 → 大纲 → 写作 → 导出」流水线；标段级资料与数据集只准备一次。「项目」一词此后仅指标段。
- 层级分配：
  - **标段级共享**：资料 source_files(project_material)、检索切块 chunks、图片 images、数据集 datasets、标段参数 project_params。
  - **方案级**：工法 procedure_key、方案参数 document_params、计算书 calc_items/calc_runs（条目集由 procedure.algorithm_keys 决定）、大纲 outlines、章节 chapters、引用 chapter_refs、阶段 stage、导出 docx、**模板 template、优秀样例 exemplar、经验条目（修改记忆）**。
- 参数分流：抽取仍产出扁平候选，由工法模板声明哪些规范名归方案级，其余默认标段级；确认时按归属落两层（不要求用户逐条手选层级）。
- 经验范围：`scope ∈ {document, global}`，取代 D13/D33 的「project 级修改记忆」；global 层不变。
- 影响：修订 D24（项目=单文档）；D11 模板/exemplar 下沉方案级；D13/D33 修改记忆下沉方案级；D1 产品定位由通用技术方案收窄为特高压专项施工方案（组塔）待后续显式确认；D26 单用户无鉴权与需求 §2（10 人并发 + 角色 + 最小身份）冲突，待后续裁决。
- 来源：2027-01-02 用户裁决（grill-with-docs Q1）。

**D37 参数两层模型与版本化（需求基线 §3/§5.3，重述 architecture-review A2）**
- 存储：单表 `param_items` 加层级判别，不拆两表。加 `document_id TEXT NULL REFERENCES documents(id)`（NULL=标段参数，非 NULL=方案参数；分流由工法模板声明驱动，D36）；唯一性用两个部分唯一索引——标段级 `WHERE document_id IS NULL` → `(project_id, canonical_name, unit, value)`，方案级 `WHERE document_id IS NOT NULL` → `(document_id, canonical_name, unit, value)`。
- 类型：加 `data_type TEXT CHECK(text/number/enum) DEFAULT 'text'` + `enum_options_json` 列；**本期仅加列，number/enum 写入校验后续再做**（涉及单位换算等，待单位机制明确）。
- 版本化：新增 `param_versions(id, project_id, document_id NULL, version, snapshot_json, confirmed_by, confirmed_at, created_at)`，按「层级 × 方案」粒度——标段参数确认→标段级一版，方案参数确认→该方案一版；快照不可变、只增不改，`value` 仍为当前值（向后兼容）。**裁决 architecture-review §7 待定：取项目/方案级，不做分组级**（分组级待 B1 工法实体化后再议）。
- 确认：标段参数与方案参数均需总工确认，记录确认人/时间/版本；confirm 端点同事务写快照。
- 影响：D29 清单加层级归属，分组/截断/冲突规则复用单套；计算绑定引用 param_version（待 Q6）；身份字段 confirmed_by 待 Q8 最小身份裁决。
- 来源：2027-01-02 用户裁决（grill-with-docs Q2；类型校验本期仅加列）。

**D38 数据集建模——需求驱动、格式无关、模型学习抽取（需求基线 §3/§5.5；收回 A2/A4 未覆盖的数据来源层）**
- 原则：**不预设输入格式**——同一批数据散在 pdf/docx/xlsx/csv，列异构、含合并子行（A/B/C/D）与编码串（如 `1-10+18+19+23+13`），无固定列 schema 可依。**抽取手段交给模型学习**：入数 agent 读标段内任意格式文件，自行判断结构、抽取「需求指定的数据点」，产出规范化行 + **逐字段出处**（file/介质/sheet/行/单元格）；确定性规则校验（段重合计=塔重、全高↔段数）+ 异常标注 + 人工校对 + **锁定版本**（不可变，重导入→新 version）；极值只引用 locked。
- 需求profile（定义「建哪些模」）：**由工法的算法输入自动导出**——每个 `ParamSpec` 标注 `来源=数据集极值` 者聚合为该工法数据需求点，附表额外列单独声明；需求/算法/附表同源，加算法即多要一数据点，不漏抽。
- 数据集单元：**标段级统一数据集**，字段集=标段内各方案需求**并集**；某方案按自身需求取用并算极值，不随方案数复制（承 D36「方案引用同一份」）。
- 存储：`datasets(id, project_id, version, status('draft','locked'), rows_json, anomalies_json, provenance_json, locked_by, locked_at, ...)`，`UNIQUE(project_id, version)`；**放弃 kind 固定列 schema**，改由需求profile + 出处定义。
- 能力缺口：M1 现仅 MinerU 文档解析；**xlsx/csv 需新增直读通道**（sheet XML 或换库），归入数据集切片，不单列里程碑。
- 影响：calc 输入来源新增「数据集极值」通道（接 Q4/§5.1）；**B1 procedures 实体上调优先级**——须携带「算法输入来源标注 + 附表列声明」，是数据需求与计算条目集的共同来源。
- 来源：2027-01-02 用户裁决（grill-with-docs Q3）。

**D39 计算输入来源契约与极值取值（需求基线 §5.1/§5.2；修 calc runner 默认取值缺陷）**
- 输入契约：每个算法输入声明 `source ∈ {param, dataset_extreme, upstream, manual}` + 绑定——`param`→(层级, 规范名，取已确认 param_version)；`dataset_extreme`→(数据集字段, 聚合 max/min…, 可选过滤，取 locked 版本极值)；`upstream`→(依赖算法 key，注入其 confirmed run 结果，规范化现 depends_on)；`manual`→(总工填值 + 理由，承载 §5.2 口径差异「采用值」如地锚 3.8%)。**判定规则(check)引用的数值必须是绑定输入，禁止硬编码常量**（修 anchor_capacity 把 demand=17.66 写死进 check limit 的 bug）。
- 留痕：每次 run 快照逐输入记录 `{来源类型, 取值, 出处, 最不利理由}`——dataset_extreme 记塔号+行号+数据集 version，param 记 param_version+confirmed_by，upstream 记上游 item+run version，manual 记填值人+理由。满足 §7.2「任一数值可追溯」。
- 极值组合策略（§5.1 原文默认，确认）：默认各数据点**各自独立取最不利**（保守包络）；一组相关输入落到**不同塔号**（最重塔≠最大根开塔）→ 界面显式提示「极值组合不对应单一塔号」；总工可改判为「锁定单一塔号整行取值」或人工指定组合。
- 取数范围：支持**方案级塔位过滤**，默认全标段、可设过滤条件；过滤器为可扩展谓词集合（塔型集合 / 桩号区间 / 高度段 / 显式塔号清单等，具体形态留数据集与 calc 切片细化），方案可选携带 scope，无 scope 即全标段极值。
- 影响：`ParamSpec` 加 source+binding；`resolve_inputs` 改为按 source 分派取值（现仅读默认值，上轮 P0）；`upstream` 须校验上游 confirmed 状态（现无视）；`manual` 采用值进 §5.2 留痕。
- 来源：2027-01-02 用户裁决（grill-with-docs Q4）。

**D40 工法实体化——全局版本化知识包（需求基线 §3；architecture-review B1/B2，经 D38 上调优先级）**
- 范围：**工法知识库 = 全局版本化共享**——所有标段引用同一份，随代码/知识包发布，可审计；标段级自定义留后续。方案绑定 `procedure_key@version`，升级显式触发（接 architecture-review B2 知识包锁版）。
- 承载：① 章节骨架/写作规范（复用现有 `tower-erection` 基座 + `procedures/{key}` 覆盖层 skill 树，**不新建平行体系**）；② `algorithm_keys[]`——引用全局算法库的子集（算法本体不随工法复制）；③ `data_requirements`——由所选算法 `source=dataset_extreme` 标注自动派生（D38）；④ `default_template_key`——建议模板。现有 skill frontmatter 的 `calc_refs` 保留为章↔算法人工兜底声明（接 A4 chapter_refs）。
- **附表/附件不写在工法里**：改由**方案的模板 docx 决定**——模板含哪些附表/附件、列如何排布，对应方案就产出哪些。即「附表结构来自模板（方案级，需解析模板得到附表/附件清单与列定义），内容来自锁定数据集/计算结果（LLM 映射回填，格式无关同 D38）」。工法不再声明附表列。
- 混合：**混合 = 一个预置工法 key**（自带并集 `algorithm_keys` + 自己的 skill 覆盖树），保持 `document → 单一 procedure_key`，不做运行时多工法组合。
- 影响：算法库保持全局、工法引用子集；新增「**模板附表/附件解析 + 数据回填**」能力（归附表/导出切片，风险见 §7 后续）；architecture-review B1 `procedures` 表的 `skeleton_json`/附表职责改由模板承担，表结构相应精简。
- 来源：2027-01-02 用户裁决（grill-with-docs Q5）。

**D41 计算书实例化、状态机与签核链（需求基线 §5.2/§5.3；修 calc runner 四缺陷）**
- 实例化：建方案时按所绑工法 `algorithm_keys` **自动 seed 方案级 `calc_items`（document_id）**，**只 seed `ready` 项**；6 条 `draft` 不进默认集（计算书=实际会算的项），总工补完口径后显式启用纳入。每次 run 快照**钉入所用 `param_version` + `dataset version`**，可答「出稿用哪版」（§7.2 追溯）。
- 状态机（方案级）：`pending ──run──▶ computed ──总工签核──▶ confirmed`；缺输入/公式待补/表达式错 → `failed`；输入来源（参数/数据集/上游）版本变化 → `stale`。
- **签核语义（核心）**：
  - **重算不保留签核**——任何新 run 只到 `computed`，`confirmed` 必须对应**当前 run**，数值变了旧签字即失效，需总工重签；
  - 「全部计算」只对 `pending/stale/failed` 执行，**跳过 `confirmed` 除非对该项显式重算**（修现 runner `compute_all` 覆盖 confirmed 的 P0）；draft 项不计入失败（默认已排除，若显式纳入则报 `formula_pending` 而非 failed）；
  - 签核**逐项**记录 `confirmed_by / confirmed_at / 对应 run 版本`（`003_calc.sql` 缺这两列，随 M4 迁移补），支持批量勾选但留痕到项；
  - **不设「整本计算书定稿」动作**——导出门禁直接判定「被正文引用的项是否全部 `confirmed` 且 `passed`」，少一层状态。
- 联动链（修现 runner 三缺陷）：`resolve_inputs` 按 D39 `source` 分派取值（不再只读默认值）；**上游注入须校验上游处于 `confirmed/computed`**；stale 走**传递闭包**（A→B→C 全标，非一跳），再驱动引用章节 stale（复用 A10，`stale_reasons` 加 `calc` 维度）；add_run + 更新 item + 标 stale + 联动章节**全程单事务**（一个同步函数经单次 `asyncio.to_thread`，守 M2 分层）。
- 影响：`repositories/calc.py` 补 `confirmed_by/at` 允许字段与原子 next_version；`services/calc/runner.py` 四处改动；`calc_runs` 增 `param_version`/`dataset_version` 列。
- 来源：2027-01-02 用户裁决（grill-with-docs Q6）。

**D42 外部工具通道推迟；数据冲突=人工裁决+明显错误自动识别（需求基线 §5.7/§8；architecture-review A6 延期）**
- **工具通道本轮整体推迟**（用户：对接方式还没想好，§8 协议 HTTP/MCP/直连待定）：不建 `tool_providers` / `tool_calls` 表、不做网关、不对接任何工具。架构仅预留扩展位——数据集出处枚举含 `tool_call`（先不实现）、参数 `source` 枚举未来加 `tool`；后续接入时按 A6 方案落，不影响已锁数据结构与 D38/D39 契约。需求 §5.7 视为已裁方向、未排期实现。
- **数据冲突与质量策略（通用入数原则，适用于文件抽取多源及未来工具源）**：
  - 明显错误——单位/量级/类型违规、合计校验失败（段重合计≠塔重等 §5.5 规则）——由**规则校验 + 大模型自动识别并标注**，给出建议修正，进人工校对队列；
  - **真实冲突**（多源/多文件各自合理的值不一致）→ **标冲突待人工裁决，任何方向都不静默覆盖**；不采纳「工具优先」的自动定权；
  - 校对与锁定责任沿用 §8 建议：编制者校对、总工锁定（D38 流程内）。
- 影响：architecture-review 批次 A 第 5 项（A6 工具网关）**移出本轮批次**；验收不含工具通道；`003` 之后的 M4/M5 迁移不含 tool 表。
- 来源：2027-01-02 用户裁决（grill-with-docs Q7）。

**D43 阶段机下移方案 + 派生唯一写入（重写 architecture-review A3）**
- 归属：**阶段属于方案（document），五值** `params_pending → calc_pending → outline_pending → writing → completed`；新建方案从 `params_pending` 起。**标段不再有阶段**——资料（文件/数据集）是标段级资产，其充足性只作**资源提示**，不做门禁、不进状态机；`projects.stage` 退役为迁移期兼容缓存（新代码不读不写）。
- 派生方式（对 A3「读时派生」的修正）：`services/stage.py::derive_stage(document 作用域事实)` 纯函数是 stage 的**唯一写入者**——每次实体状态变化（参数确认、计算签核、大纲确认、章节状态迁移）在**同一事务内**重算并落 `documents.stage`；存量列仍是 18 处 `ensure_stage` 门禁的**唯一读取源**（门禁与前端契约几乎不动，只换 owner）；业务代码禁止手写 stage；以**对账测试**断言「列 == 派生值」恒成立兜漏调风险。放弃 A3 原伪代码（分支方向错、漏 completed 路径、CHECK 实际 5 值）。
- 门禁强度：`calc_pending` 出口 = 该方案计算项**全部 `confirmed`**（**硬闸门**，落实「计算书是写作输入」）；无计算项的工法自动跳过该轴直接进 `outline_pending`；`completed` 后引用链 stale 可将阶段**退回 `writing`**（A10 联动）；导出一致性门禁**不占阶段**，独立判定。
- 影响：004+ 迁移加 `documents.stage` 列；guards 的 owner 从 project 换 document；前端左栏阶段轨改方案级（六步导航 = 标段资料 + 方案五阶段，归前端多方案改造切片）。
- 来源：2027-01-02 用户裁决（grill-with-docs Q8）。

**D44 引用关系表与三向联动（architecture-review A4，采纳；修订 calc-design §7.3）**
- **关系表**：`chapter_refs(chapter_id, ref_type, ref_id, ref_version, created_at)`，主键 (chapter_id, ref_type, ref_id) + 反查索引 (ref_type, ref_id)；本期 `ref_type ∈ {param, calc, image}`（skill 属写法层不进失效链；table 待附表切片）。**双写**：表为真相源，`stale_reasons_json`/`calc_refs_json` 降级为展示缓存，写入时同步维护。失效传播与导出门禁改走一条 SQL（`WHERE ref_type=? AND ref_id=?`）。
- **引用主通道收紧为占位符**（修订 calc-design §7.3「占位或自然语言均可」）：凡引用计算结论/参数值的数值，正文**必须**写 `{{calc:key}}` / `{{param:name}}`——写作提示词硬约束，章节保存时确定性校验（正文出现 calc_block 清单内的带单位数值却未用占位 → 警示）。自然语言只做非数值性描述。理由：附件1「只列被引用项」、导出版本门禁、stale 传播都需要确定性引用清单，模型从自然语言反推引用不可靠，误报污染签核链。占位符导出时替换为「附件1 第 n 项」并锁定 `ref_version`。
- **参数引用同权**：现行「确定性数值扫描」保留但降级为**兜底校验**（防漏写占位与改值后残留旧数），不再是引用识别主通道。
- 影响：A10 stale 横幅、导出门禁、附件1 清单全部改读 `chapter_refs`；skills frontmatter `calc_refs` 保留为章↔算法的**预声明**（写作前注入提示），实际引用以正文占位符解析落表为准；前端章节编辑器需支持占位符插入与校验提示。
- 来源：2027-01-02 用户裁决（grill-with-docs Q9）。

**D45 最小身份与确认留痕（修订 D26；architecture-review C1 由 P2 上调至本轮）**
- **登录形态**：**最小密码登录**——`users(id, username, display_name, password_hash, role)` 单表 + 签名 Cookie 会话，不引认证框架。否决「点选用户名免密」（免密=可冒充总工签字，确认链失去可信度）。§8 域账号待定 → actor 与认证来源解耦，将来换 LDAP/域账号只替登录端点，留痕结构不动。
- **角色两档生效，不做权限矩阵**：`编制者 / 总工`（管理员仅留枚举值，本轮不实现）。全员可读可编；**仅三类动作服务端硬校验角色=总工**：① 参数确认（含**标段参数**与方案参数，均不得由编制者自确认）② 计算签核 ③ 数据集锁定。其余（抽取、编辑、写作、导出）编制者即可。此即需求 §2「最小」的落点。
- **留痕贯穿**：所有确认/签核/锁定/改输入写库点，actor **一律服务端从会话取**（禁止请求体传名字，杜绝冒充）；落 `user_id + display_name 快照`（改名/删号历史仍可显示）；`writing_runs`、导出记录、（未来）工具调用同样带 actor。存量无主记录迁移标 `legacy`。
- **首登/初始化**：首启自动创建 admin 引导账号（初始口令走启动日志/本地配置文件，非注册页），登录后自建用户；不做自助注册。
- 影响：D26「单用户本地无鉴权」被修订为「内网 10 人 + 最小密码登录 + 两档角色」；guards 增 `require_role`；新增 `users` 表与 `/api/auth/*`（登录/登出/当前用户）；前端需登录态与用户上下文（并入前端多方案/阶段改造切片）。
- 来源：2027-01-02 用户裁决（grill-with-docs Q10）。

**D46 装配与导出：blocks 渲染面、模板底、OMML 公式、附表契约（采纳 A1；落实需求 §5.6；§8 两待定项清算）**
- **blocks 唯一渲染面**（A1 采纳）：`services/document/blocks.py` 纯数据 `Block/Section/Document`，本期四来源——正文段落（占位符已替换，D44）、公式（`calc_runs` 四件套快照 block）、附表（列定义+行）、附件（文件引用）；`render_docx(document)` 只认 blocks；四段式 `封面→目录→正文→附件1→附表→其它附件` 由装配器排序。**正文引用位与附件1 为同一 formula block 的两处呈现**，数值同源由数据结构保证（验收第 3 条）。澄清：`document.py` 现已是纯装配（评审稿"直连 repo"失实），真缺口是 docx 渲染与附表。
- **版式机制**：python-docx 以方案模板 docx 为 `Document()` 样式底打开，字体/页边距/页眉页脚/标题表格样式全部继承；宽附表以**分节+横向页**插入、表头重复；**目录 = Word TOC 域**，导出插域、打开时 F9/提示更新——不做静态假目录（页码必漂移）。§8「模板样式覆盖范围」风险待实际模板验证，解析失败样式显式报缺不静默。
- **公式呈现**：**OMML 优先**——LaTeX→MathML→OMML 纯 Python 链（lxml+XSLT，无 pandoc，内网离线装），总工可在 Word 内直接复核；单项转换失败**降级规范文本式**（上下标+分数线排版）并在导出报告留痕。前端仍等宽文本（calc-design §9.5 不变），LaTeX 只服务此链路。
- **附表契约**：方案**绑定模板时**即解析附表/附件清单与列定义（LLM+规则提取 → 编制者校对 → 锁定），清单即该方案的**导出契约**（渲染期不临时决定）；**导出时**由锁定数据集/计算结果映射回填（D40 通道），回填数值走同一套确定性校验（段重合计、极值一致性），不一致阻断导出。归 §6 范围（附表+基础导出本轮落地）。
- 来源：2027-01-02 用户裁决（grill-with-docs Q11）。

**D47 知识包锁版语义与事件契约门禁（architecture-review B2/§7 待定 + B3 P0 收口）**
- **锁版**：方案创建即钉 `procedure@vN`（包内 = skill 覆盖层@版 + `algorithm_keys[]` 引用全局算法 `key@version` + `data_requirements`，D38/D40）；标段参数/模板 docx 等方案级上传物按内容哈希留版本，不入包。
- **升级语义**：工法发布 vN+1 **不动存量方案**；总工对某方案显式「切换版本」→ 一次影响面计算：算法集/skill 差异命中的计算项 → `stale`、经 `chapter_refs` 反查引用章节 → `stale`（复用 D41 传递闭包 + D44，**不建平行失效机制**）。已 confirmed 且未受影响的章节不重生——§7 待定「仅对未确认章节生效」由此自然成立。放弃「按阶段分层自动跟进」。
- **算法版本**：registry 每条显式 `version` 字段，改公式必须手动 bump，run 快照钉 `algorithm_version`；**registry 文件改动不自动 stale 历史 confirmed 项**（审计稳定 > 自动感知），升级仅经方案显式换版路径生效。
- **SSE 事件契约**：事件名单一事实源（后端常量清单，前端共享/生成），契约测试断言「前端订阅集 ⊇ 后端广播集」，**列为每片合并验收前置**。首刀修复现存错配：前端订 `outline.updated`、后端发 `outline.completed`（上轮 P0），并补 `outline.failed` / `params.extract.failed` / `file.parse.status` 订阅、清死订阅（`file.created/deleted`、`params.confirmed`）。
- 来源：2027-01-02 用户裁决（grill-with-docs Q12）。**本轮 grill 收敛：D36–D47 十二裁齐。**

## 被推翻 / 被修订的决策

| 原决策 | 状态 | 取代者 | 原因 |
|--------|------|--------|------|
| MVP 无 RAG，参考文件直接注入上下文（D22） | 已推翻 | D9 检索机制 | 需求要求写作中主动检索；资料规模超出一次性注入的上下文预算 |
| 内置默认模板可选 + 自由起草（D23） | 被修订 | D11 模板机制 | 用户上传历史方案成为模板主路径；内置骨架降为辅助，自由起草保留 |
| 图片点击替换仅适用模板图片（D7 范围限定） | 被修订 | D25 图片使用范围 | 资料图片可用于正文，替换不再限于模板图片 |
| 写作检索走 FTS5 search 工具（D9 检索通道） | 被修订 | D27 检索分工 | 写作智能体改用 AgentScope 自带 Grep/Read/Glob 做 agentic 检索；FTS5 ranked 检索保留给参数候选提取等确定性场景 |
| 参数候选提取只走 FTS5 ranked 检索（D27 实施口径） | 被修订 | D28 参数检索通道 | agentic 文件检索对参数抽取同样可行，改为可配置并保留 `ranked` 为默认与验收基线；agentic 须配确定性锚定工具 |
| 项目=写作目标+资料集，单文档（D24） | 被修订 | D36 标段→多方案实体边界 | 需求基线 §3：一个标段含 N 份方案；project 改指标段，新增 document 成文单元，参数/计算/章节/模板/经验下沉方案级 |
| 单用户本地无鉴权（D26） | 被修订 | D45 最小身份 | 需求 §2 要求本轮最小身份标识与确认留痕：密码登录 + 编制者/总工两档 + actor 服务端落库 |
