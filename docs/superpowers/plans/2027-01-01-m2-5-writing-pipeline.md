# M2 切片 5 实现计划：逐章写作流水线 + SSE 流式 + chapters API

> 设计依据：docs/m2-design.md §5.1/§5.3/§5.5/§5.6、§6.2/§6.3（章节）、§7、§11.1/§11.5/§11.6/§11.7、§13.3/§13.4、§14、§15、§16。
> 分支：`yanheng799/m2-5-writing-pipeline`（自 main d84d13d，切片 1–4 已合并）。
> 工作流：TDD（红→绿→重构）；每任务可独立验证；`uv run pytest` + `uv run ruff check src tests scripts` 全绿后提交 `(M2-5)`。
> 经验召回/提炼属切片 6：本切片经验块恒为空、confirm 返回 `experience_run_id=null`。
> stale 联动/recheck/document 属切片 7：本切片不实现（confirm 清空 stale_reasons 的编辑语义除外）。

## 裁决与口径（本计划固定）

- generate 门禁：stage ∈ {writing, completed}（C1）；章节 status ∈ {pending, failed, awaiting_confirm, stale}；confirmed → 409 `chapter_confirmed`；前序章未全 confirmed → 409 `chapter_out_of_order`；在途 → 409 `chapter_busy`；解析在途（lock.locked）→ 409 `project_busy`；key 缺失 → 503 `model_unavailable`。
- confirm 门禁：stage ∈ {writing, completed}；status ∈ {awaiting_confirm, stale, confirmed}；writing → 409 `chapter_busy`；pending/failed → 409 `chapter_not_confirmable`（设计未列码，本切片补充，PR 说明标注）；项目重任务在途 → 409 `project_busy`（与 outline confirm 同型）。
- 受理原子性：`accept_chapter_generate` 单事务（查在途 run + 建 run + 章置 writing + 删 reviews + 清错误/truncated + 清上一轮 `review_issues_json`/摘要 + 可选 target_chars + completed→writing 迁移）；端点同步预检 lock.locked() 后一次 to_thread 进入，无中间 await 点（§5.5 实现口径）。
- 续写/重写均走流式写作调用，delta 一律推 `chapter.delta`；续写 ≤ max_continuations，仍 length → truncated=1；重写 ≤ max_rewrites，评审 ≤ max_rewrites+1 轮。
- 评审 JSON 解析失败 → 1 条 medium/structure「评审输出不可解析」issue，停止重写（不重试评审）。
- 每轮 chapter_reviews.revised_md = 该轮定稿正文；applied=1 表示该轮之后执行了重写（repo 新增 mark_review_applied）。
- 最后一轮 issues_json 写 chapters.review_issues_json；有 issues 不阻断交付。
- 摘要：流水线末尾 regenerate_summary（切片 4），失败 summary_stale=true 不阻断。
- 失败：部分正文写回 content_md（含流式中断时已推送的增量）；异常统一 `model_error`（retryable=true，章节 error_code 收敛到 §5.6 取值集合，sqlite3.Error 额外记 error 日志）；run failed + chapter.failed SSE。
- word_count = 去空白字符数（与模板字数同口径）；summary_stale = 有正文且 sha256(content_md) != summary_source_hash。
- connected 载荷新增 project 键：{stage, running:{run_id,kind,chapter_id}|null, counts:{chapters_total,chapters_confirmed}}；既有断言同步更新。
- rewrite_instruction 截断 1000 字落 run meta_json（终态 meta 保留该键，供切片 6 提炼）；target_chars >0 落 chapters.target_chars（跨重生成保留），≤0 → 422 validation_error。

## 任务

### 任务 1：配置 + 模型工厂 + FakeModel 流式
- [x] config：`chapter_max_tokens=4096`、`max_rewrites=2`、`max_continuations=2`（§15）。
- [x] models：purpose=writing → Parameters(temperature, max_tokens=chapter_max_tokens)。
- [x] FakeModel：script 项可为 async generator（流式 ChatResponse  chunks）；`stream_script()` 辅助（增量块 + is_last 完整块 + finished_reason）。
- [x] 测试：test_config / test_agents_models 增断言；test_fakes_model 流式形状。

### 任务 2：repo 扩展
- [x] RunsRepo.try_create 增 `chapter_id`/`meta_json` 参数（保持单事务查+建）。
- [x] ChaptersRepo：`list_full`（SELECT * 供 API 派生）、`counts`（total/confirmed）、`mark_review_applied`。
- [x] 测试：test_repositories_m2 增例。

### 任务 3：services/writing.py 纯函数
- [x] `build_writing_prompt`（§13.3 逐字骨架 + heading_prefix + files_dir 绝对路径 + 图片 URL 规则 + rewrite_instruction 段）。
- [x] `REVIEW_PROMPT`（§13.4 逐字）+ `build_review_input`（正文/要点/参数块/经验/摘要）。
- [x] `parse_review_issues`（剥围栏；失败 → 单条 medium/structure）。
- [x] `strip_repeated_heading`（续写开头重复标题行剥离）。
- [x] `chapter_list_item` / `chapter_detail`（派生 summary_stale/word_count/review_issue_count/stale_reasons/truncated bool；detail 附 reviews）。
- [x] 测试：test_writing_service.py 纯函数组。

### 任务 4：受理事务 + 流水线编排
- [x] `accept_chapter_generate(db, pid, cid, target_chars, rewrite_instruction) -> dict|None`（单事务，见口径）。
- [x] `run_chapter_generate(ctx, pid, cid, run_id)`：锁内 started → assemble（切片 4）→ 写作流式（reply_stream + TextBlockDeltaEvent → chapter.delta；最终 Msg.finished_reason=length → 续写）→ 评审/重写循环 → 摘要 → awaiting_confirm + run succeeded + SSE；失败路径部分正文写回。
- [x] 工具装配：写作 build_project_toolkit(files_dir)；评审 同 + locate_chunk FunctionTool（ALLOW）；files_dir 不存在则创建。
- [x] 测试：FakeModel 脚本驱动——正常链（started→delta→review→awaiting_confirm）、重写 1 轮、重写上限、评审解析失败、续写 2 次仍 length → truncated、模型异常 → failed 部分正文、rewrite_instruction 注入与 meta 保留。

### 任务 5：api/chapters.py + 路由
- [x] GET ""（列表派生字段）；GET /{cid}（详情 + reviews）；POST /{cid}/generate（202 + BackgroundTask 直接 await 型）；POST /{cid}/confirm（编辑重算摘要、清 stale_reasons、全 confirmed → completed + project.stage、chapter.confirmed SSE、experience_run_id=null）。
- [x] main.py 注册路由（prefix /api/projects/{project_id}/chapters）。
- [x] 测试：test_chapters_api.py——门禁矩阵（stage/status/order/busy/confirmed/503/422）、列表/详情形状、confirm 编辑与重确认、completed 迁移、target_chars 持久。

### 任务 6：SSE connected.project + 集成
- [x] event_frames connected 增 project 键（to_thread 查 stage/running/counts）；更新既有 connected 断言。
- [x] 集成：参数确认 → 大纲确认 → 逐章 generate（含 1 次重写）→ confirm → 全 confirmed → completed 全链路（FakeModel）；SSE 事件序列断言（手动 ASGI 驱动或 event_frames 直驱）。
- [x] 重启恢复既有测试保持绿（writing 章 → failed(interrupted)）。

### 任务 7：收尾
- [x] .env.example 增三个新配置注释行；docs/roadmap.md 进度更新（切片 3/4 已合并、切片 5 状态）。
- [x] 全量 `uv run pytest` + ruff 绿；提交、推送、开 PR（base main）。