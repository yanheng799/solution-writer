# M2 切片 4：上下文预算装配 + 章节摘要 + rollup 压缩 实现计划

> **面向 AI 代理的工作者：** 逐任务实现此计划，TDD（先失败测试）。步骤使用复选框（`- [x]`）语法跟踪进度。

**目标：** 实现 m2-design.md §18 切片 4（审查修订 I2 顺序：流水线的依赖前置）——`services/context.py`（大纲目录/参数筛选/经验块/篇幅目标）、`services/summary.py`（章节摘要生成与重算、前序摘要拼接、rollup 压缩缓存与硬截断）。本切片**不含** API 端点与写作流水线（切片 5）、经验召回（切片 6）。

**架构：** 纯函数（目录截断/参数筛选/硬截断/模板字数中位数）可独立单测；模型调用经 `AppContext.model_factory("summary")` + AgentScope `Agent.reply`（无工具纯文本调用，§14）；DB 写经同步函数一次 `asyncio.to_thread`（CLAUDE.md 事务规则）。

**技术栈：** agentscope 2.0.13 / SQLite / pytest（FakeModel 零网络）

**规格：** docs/m2-design.md §11.2（上下文预算逐字）、§11.3（摘要）、§11.4（rollup）、§13.5/§13.6（提示词逐字）、§15（配置）。另按 2027-01-01 补充裁决（PR #25）：`target_chars` 默认 = 模板各章字数中位数。

**前置事实（main 已有）：**
- `ChaptersRepo`（list_by_project 含 summary 列、update）、`RollupsRepo`（get/put/invalidate_from/delete_all）、`ParamsRepo.list_by_project`、`ExperiencesRepo`、`FileRepo`
- `agents/models.py::build_model(settings, purpose)`；`tests/fakes_model.py::FakeModel`（ChatResponse 脚本）
- `AppContext`（db/settings/model_factory）；`make_app(model_factory=lambda purpose: fake)`
- `DashScopeChatModel.Parameters` 含 `max_tokens` 字段（已实测）

## 全局约束

- 预算按字符数近似 token（中文 1 字 ≈ 1 token，§11.2）：目录 1500、本章 300、参数块 1500（≤20 条）、前序摘要 3600（`SOLUTION_WRITER_CONTEXT_SUMMARY_BUDGET`）、经验 600。
- 参数筛选（§11.2 逐字）：候选 = confirmed/modified；title/outline_note 子串命中参数名或值者优先 ≤20；命中不足 8 按 occurrences 降序补足到 8（总数仍 ≤20）；rejected/candidate 永不注入；kind=table ≤3 条；冲突组多值逐条注入加注「资料存在多个取值，须按本章语境选用」。
- 摘要（§11.3）：评审后独立调用（温度 0.2、max_tokens 512）；≤300 字四段（结论/决策/参数/约束）；落 `summary` + `summary_source_hash=sha256(content_md)`；重算失败不阻断——旧 summary/hash 保留，派生 `summary_stale`，warning 日志。
- rollup（§11.4）：拼接 1..N-1 章非空摘要 ≤3600 直用；超 → 查缓存 (pid, upto=N-1) → 命中直用 / 未命中调模型压缩（§13.6）写缓存；压缩仍超 → 硬截断**原始摘要序列**（保留距当前章最近的，从最早丢弃）+ warning（含丢弃章数）；摘要重算 → `invalidate_from(该章 order_index)`。
- 提示词 §13.5/§13.6 逐字。
- 提交信息中文 conventional commits，带（M2-4）。

## 关键设计裁决（规格未定死处的实现决定）

1. **target_chars 解析顺序**（PR #25 裁决 + 2027-01-01 用户补充「每章可给大概字数」）：**章节级 `chapters.target_chars`（用户值，>0）> 显式 `SOLUTION_WRITER_CHAPTER_TARGET_CHARS` > 模板中位数 > 2000**。章节级入口 = generate 请求体可选 `target_chars`（切片 5 接端点，本切片落列与解析）；新迁移 `002_chapter_target_chars.sql`（001 已应用不可改）。模板 = 首个 `category='template'` 且 `parse_status='completed'` 文件的 full.md（created_at 序）；按 level-1 标题（`^# `，代码围栏外）切章，各章去空白字符数取 `statistics.median`，clamp [500, 4000]；无模板/切不出章 → 2000。纯函数 `template_target_chars(md: str) -> int | None` 可单测。
2. **摘要服务端截断 300 字**：提示词约束之外服务端兜底截断（预算不变量，与经验 content 120 字截断同型）。
3. **硬截断作用于原始摘要序列**而非压缩产物（压缩产物是单块文本无法按章丢弃；§11.4 步骤 3「从最早章开始丢弃」口径）。
4. **经验块本切片只做格式化**（`format_experience_block(items, budget=600)`）；召回查询切片 6 交付，`assemble_writing_context` 收 `experiences: list[dict]` 参数（切片 5 暂传空列表）。
5. **build_model 扩展**：purpose="summary" 时 `Parameters(max_tokens=settings.summary_max_tokens)`；其余 purpose 不变。
6. **摘要/压缩调用形态**：`Agent(name, system_prompt, model)` 无 toolkit，`await agent.reply(Msg(...))`，`get_text_content()` 取文本（与切片 2 同型，FakeModel 直接可测）。

## 任务 1：配置 + 模型工厂扩展 + 章节字数列

- [x] `config.py` 增 `context_summary_budget: int = 3600`、`summary_max_tokens: int = 512`、`chapter_target_chars: int | None = None`
- [x] `agents/models.py`：summary purpose 带 max_tokens
- [x] `migrations/002_chapter_target_chars.sql`：`chapters.target_chars INTEGER`（可空，CHECK >0）；`ChaptersRepo` 可更新/列表列纳入
- [x] 测试：test_config 增默认值断言；test_agents_models 增 summary max_tokens 断言；迁移测试 user_version 3

## 任务 2：services/context.py 纯函数

- [x] `build_outline_toc(chapters, budget=1500)`：层级缩进 title + note 截 60 字；超预算退化为纯 title 列表
- [x] `select_params(params, title, outline_note, limit=20, min_fill=8)`：状态过滤 → 命中优先 → 补频 → table ≤3
- [x] `format_params_block(selected, conflict_keys)`：每行「名称：值 单位」；冲突组加注
- [x] `format_experience_block(items, budget=600)`：短句列表截断
- [x] `template_target_chars(md)` / `resolve_target_chars(ctx, project_id)`
- [x] 测试 tests/test_context.py：目录截断两档、命中优先/补频/上限/table 限额/rejected 排除/冲突加注、模板中位数/clamp/无模板回退/显式配置优先

## 任务 3：services/summary.py

- [x] §13.5/§13.6 提示词常量（逐字）
- [x] `generate_summary_text(ctx, title, content_md) -> str`（模型调用 + 300 字截断）
- [x] `store_summary(db, chapter_id, content_md, summary)`：单同步函数——update summary/hash + rollup invalidate_from（一次 to_thread 内）
- [x] `regenerate_summary(ctx, chapter) -> bool`：成功 store 返回 False；失败 warning + 返回 True（summary_stale）
- [x] `hard_truncate_summaries(entries, budget) -> (text, dropped)` 纯函数
- [x] `build_summaries_block(ctx, project_id, upto_order_index) -> str`：拼接 → 缓存 → 压缩 → 硬截断
- [x] 测试 tests/test_summary.py：生成与 hash 落库、重算失效 rollup、失败保旧值、缓存命中零模型调用、压缩写缓存、硬截断保最近 + 丢弃数

## 任务 4：装配入口

- [x] `assemble_writing_context(ctx, project_id, chapter, experiences=[]) -> dict`：toc/chapter/params/summaries/experience 五块 + target_chars（供切片 5 填 §13.3 模板）
- [x] 集成测试：真 SQLite + FakeModel 全链路装配（含超预算触发压缩）

## 验收

- `uv run pytest` 全绿；`uv run ruff check src tests scripts` 无告警
- 切片 5 可直接消费 `assemble_writing_context` 与 `regenerate_summary`