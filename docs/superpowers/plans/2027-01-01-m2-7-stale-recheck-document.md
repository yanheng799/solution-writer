# M2 切片 7：参数变更 stale 联动 / recheck / recheck-all / document 汇总

> 依据：docs/m2-design.md §9.5（A10 联动）、§6.3（recheck / recheck-all / document）、
> §7（chapter.stale / chapter.rechecked）、§5.1（stale 不回退 completed）。
> 分支：`yanheng799/m2-7-stale-recheck-document`（自 main c878fe2，PR #28 合并后）。

## 裁决与口径（设计缺口补位 / 解释，PR 说明需标注）

1. **联动与 PATCH 同事务**：`patch_param` 的 `_patch` 整体包 BEGIN/COMMIT——
   参数更新 + 章节 stale 标记在一个同步函数内完成（CLAUDE.md 事务规则）；
   UNIQUE 冲突 ROLLBACK 后不留半截章节状态。SSE（params.updated / chapter.stale）
   仍在协程体内发布。
2. **触发判定用「变更前」快照**：pre-status ∈ {confirmed, modified} 且
   value/unit/canonical_name 之一实际变化（与现值相同不算变化）；仅改 note 或
   仅改 status 不触发。stage ∈ {writing, completed} 才联动。
3. **命中口径**（§9.5 字面）：正文与匹配键双方**去全部空白 + casefold** 后
   `contains`；匹配键 = 变更前 canonical_name 与变更前 value（空键跳过）。
   章节正文成稿于变更前，旧名/旧值即正文可能出现的形态；unit 不作匹配键。
4. **reason 字段口径**：`{"param_id","name","old_value","new_value","detected_at"}`
   —— name 取**变更后** canonical_name（前端展示当前参数名）；old/new_value 为
   变更前后 value（仅改名/单位时两者相同）；detected_at=utc_now()。
   同 param_id 已存在不重复追加（防御性，正常 confirmed 章 reasons 恒空）。
   `chapter.stale` 事件载荷按 §7 表：reasons 不含 detected_at，每章一条事件、
   只含本次新增 reason。
5. **只扫 status='confirmed' 章**（stale 是独立状态，天然满足「尚未 stale」）；
   未命中不动；**completed 阶段不回退**（§5.1），document 门禁自然 409。
6. **generate 成功才清 stale_reasons**：在流水线收尾 update（status=
   awaiting_confirm 同一语句）加 `stale_reasons_json="[]"`；受理事务不清——
   生成失败时 reasons 保留供追溯。
7. **recheck 门禁**：stage ∈ {writing, completed}；章 status 必须 stale，
   否则 409 `chapter_not_stale`（设计未给错误码，补位）。**不做 busy 门禁**：
   recheck 只改 stale 章，写作流水线只触碰 writing 章，二者集合不相交；
   不改 stage（completed 不回退、writing 不推进）。单事务置 confirmed +
   reasons=[]；发 `chapter.rechecked {"chapter_ids":[cid],"batch":false}`。
8. **recheck-all**：body `{"confirm": true}` 必填——缺失或 false → 422
   validation_error；只处理 stale 章，单事务批量更新，返回 `{"rechecked": n}`；
   n>0 才发 `chapter.rechecked {"chapter_ids":[…],"batch":true}`（0 章无事件）。
9. **document**：stage ∈ {writing, completed}；存在非 confirmed 章或无章节 →
   409 `chapters_not_confirmed`（message 列出 title 与状态）；否则各章
   content_md（schema NOT NULL，空章保留空串）按 order_index 用 `\n\n` 连接，不加额外标题，
   `text/markdown; charset=utf-8`。服务层 `services/document.py` 纯拼接函数，
   门禁在端点。

## 任务

### 任务 1：stale 联动（TDD）
- [x] `services/params.py`：纯函数 `stale_hit(content_md, name, old_value)`
      （去空白 + casefold contains）；`link_stale_chapters(db, project_id,
      before, after)`（单事务内调用：扫 confirmed 章 → 命中置 stale + 追加
      reason，返回 [{chapter_id, reason}]，不自带事务）。
- [x] `api/params.py` `_patch` 包事务 + 接联动；协程内逐章 publish chapter.stale。
- [x] `services/writing.py` 收尾 update 清 stale_reasons_json。
- [x] 测试：tests/test_stale_linkage.py（匹配纯函数；触发矩阵：note-only/
      params_pending/candidate/rejected/仅改 status 不触发，confirmed/modified
      触发；名命中/旧值命中/未命中不动；reason 追加与 param_id 去重；事件载荷；
      completed 不回退；生成成功清 reasons、失败保留）。

### 任务 2：recheck / recheck-all（TDD）
- [x] `api/chapters.py`：POST /{cid}/recheck（stale→confirmed、reasons=[]、
      409 chapter_not_stale、chapter.rechecked batch=false）；
      POST /recheck-all（confirm 必填 true、只处理 stale、单事务、
      {"rechecked": n}、batch=true 事件）。
- [x] 测试：tests/test_recheck_api.py（单章/批量/门禁/422/404/事件/0 章无事件）。

### 任务 3：document 汇总（TDD）
- [x] `services/document.py` 纯拼接 + `api/document.py` GET 端点（409 列出
      title+状态；text/markdown）+ main.py 注册。
- [x] 测试：tests/test_document_api.py（顺序拼接/无额外标题/content-type/
      非 confirmed 409/stale 409/空项目 409/阶段门禁）。

### 任务 4：集成（TDD）
- [x] tests/test_stale_integration.py：completed 后 PATCH 参数值 → 命中章
      stale + chapter.stale + document 409 → recheck-all → document 200；
      另一路径 stale → generate 重写成功 → reasons 清空。

### 任务 5：收尾
- [x] 全量 `uv run pytest` + `uv run ruff check src tests scripts` 绿；
      计划勾选；roadmap 更新；提交、推送、开 PR（base main，标注裁决 1/3/4/6/7）。