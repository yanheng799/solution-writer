# M2 切片 6：经验提炼 / 去重合并 / 召回注入 / global 限流 + 模板锚点

> 依据：docs/m2-design.md §12（A9/D33）、§13.7、§6.3（experiences 只读端点）、
> §7（experience.distilled）、§10.2（大纲结构经验）、§11.2/§11.5（写作/评审经验注入）。
> 分支：`yanheng799/m2-6-experience`（自 main 34dc2f3，PR #27 合并后）。

## 裁决与口径（设计缺口补位 / 解释，PR 说明需标注）

1. **经验 run 为轻任务**：`kind='experience'` 的 writing_runs **不获取项目锁、不计入
   在途判定**（`find_running` / `try_create` 的 SQL 排除 experience）。否则 confirm
   触发提炼后立刻 generate/confirm 下一章会 409，与 §11.7「异步、失败只记日志不影响
   确认」矛盾。重启恢复仍照常转 failed(interrupted)（list_running 不排除）。
   `connected.project.running` 同口径只显示重任务。
2. **动作优先级**（§12.1 表序）：edit > rewrite > review；每次 confirm 至多 1 次提炼。
   - edit：confirm 带编辑 → 输入 unified diff（截 2k 字）+ 标题；允许 preference/structure，source=edit。
   - rewrite：最近一次 succeeded chapter run 的 meta.rewrite_instruction 非空 →
     输入指令 + 首轮评审稿（revised_md round 0，截 800）+ 当前正文（截 800）；
     允许 preference/structure，source=rewrite。
   - review：chapters.review_issues_json 非空 → 输入 issues（type/severity/suggestion）；
     允许 review，source=review。
   - 无动作 / DASHSCOPE key 缺失 → 不提炼，experience_run_id=null（confirm 不因缺 key 503）。
3. **去重口径**：normalize = 全角转半角 + 去空白与标点；完全相同 → 同项目（scope=project
   同 project_id）或全局（scope=global）既有条目 adopt_count+1（按设计字面不限 category）。
4. **关键词重合算法**（设计未定分词）：归一化文本的**字符 bigram 集合 Jaccard ≥ 0.7**，
   且字数差 ≤30%（相对较长者）。每条新条目取重合度最高的既有条目入合并组；
   每章 ≤1 次批量合并调用；失败 → 全部按新增入库。
5. **合并契约**（设计未给提示词）：输入分组（旧条目 id/content + 新条目列表），输出
   `{"merges":[{"id":<旧id>,"content":"…"}]}`；落地保留旧 id、content 截 120、
   adopt_count 相加（旧 + 组内新条目数）；输出缺失的组按新增入库。
6. **召回查询词**：title + outline_note 按空白与标点切分后的 ≥3 字词条；**无词条 →
   跳过文本匹配**直接按排序取；FTS 无命中 → LIKE '%词%' 回退（§12.4）。
7. **global 限流口径**：召回类别集合内**命中的项目级条目 <3 条**才用全局补足到 5；
   ≥3 不注入全局。入库侧：source ∈ {edit,rewrite} 强制 scope=project；
   review/template/exemplar 允许 global（模型输出 scope，默认 project）。
   召回侧：全局查询再过滤 source 白名单。
8. **模板锚点一次性**：outline confirm 成功后触发；项目已有 source=template 条目或
   无已完成解析的模板文件 → 跳过。输入 = 模板 md 前 4k 字；输出 ≤5 条 preference，
   source=template、scope 强制 project。
9. **experience.distilled 载荷**：`{"run_id","created","merged","scope":"project"}`
   （scope 为触发视角；条目本身可为 global）。失败只记日志 + run failed(model_error)，
   不发 SSE 失败事件（§7 未定义）。
10. **GET /api/experiences**：scope 仅支持 global（其余 422 validation_error）；
    limit 默认 20，≤0 → 422；category 可选过滤。
11. **大纲结构经验**（§10.2）：build_outline_context 注入 structure 召回 ≤5 条；
    **不带查询词**（结构规律跨章通用，按 adopt_count/updated_at 排序直接取）。

## 任务

### 任务 1：仓储层（TDD）
- [x] `ExperiencesRepo`：`bump_adopt(id)`、`merge_into(id, content, add_count)`、
      `list_for_dedup(project_id)`（项目级 + 全局）、`recall(project_id, categories,
      words, limit=5)`（FTS→LIKE 回退、项目优先 adopt_count/updated_at 降序、
      global 限流 + source 白名单）。
- [x] `RunsRepo`：`find_running`/`try_create` 排除 kind='experience'；
      `latest_succeeded_for_chapter(project_id, chapter_id)`。
- [x] 测试：tests/test_repositories_m2.py 追加（召回排序/回退/限流、去重读写、
      轻任务不计在途、恢复仍中断 experience run）。

### 任务 2：服务纯函数（TDD）
- [x] `services/experiences.py`：`normalize_content`、`query_words`、
      `keyword_overlap`、`parse_distill_output`（剥围栏、≤max_items、content 截 120
      记日志、category 白名单、scope 默认 project + source 强制）、`parse_merge_output`、
      `DISTILL_PROMPT`（§13.7 逐字）、`MERGE_PROMPT`、`build_distill_input`（按动作）。
- [x] 测试：tests/test_experiences_service.py。

### 任务 3：提炼编排（TDD）
- [x] `store_experiences`（去重 +1 → 合并组 ≤1 次模型调用 → 失败全新增）、
      `run_experience_distill`（BackgroundTask：读 run meta → distill 模型 → 解析 →
      入库 → run succeeded + experience.distilled；失败 run failed 只记日志）、
      `trigger_chapter_distill`（动作分流，返回 run|None）、
      `trigger_template_anchors` + `run_template_anchors`。
- [x] 测试：tests/test_experiences_pipeline.py（去重/合并/合并失败/scope 强制/
      事件载荷/失败不阻断/模板锚点一次性）。

### 任务 4：召回接线（TDD）
- [x] assemble_writing_context：experiences=None → 召回 preference+structure；
      writing.py 评审输入注入 review 召回块；outline.build_outline_context 注入
      structure 召回。
- [x] 测试：上下文/流水线断言经验内容进入写作提示词与评审输入。

### 任务 5：API（TDD）
- [x] confirm 端点接 trigger_chapter_distill（experience_run_id 真值）；
      outline confirm 接模板锚点；`api/experiences.py` 两个只读端点 + main 注册。
- [x] 测试：tests/test_experiences_api.py（列表/全局过滤/422、confirm 各动作触发、
      无动作/缺 key 不触发、轻任务不阻塞后续 generate）。

### 任务 6：集成（TDD）
- [x] tests/test_experiences_integration.py：章 1 编辑确认 → 提炼入库 → 章 2 生成
      提示词含经验（「修改被记录并提炼，后续章节可检索」验收映射）；评审经验注入。

### 任务 7：收尾
- [x] 全量 `uv run pytest` + `uv run ruff check src tests scripts` 绿；
      计划勾选；roadmap 更新；提交、推送、开 PR（base main，标注裁决 1/4/5/6/7）。