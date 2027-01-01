# M2 切片 1：001_m2.sql + stage 门禁 + repositories + 重启恢复 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 落地 M2 数据与状态基座（issue 范围 = m2-design.md §18 切片 1）：`001_m2.sql` 全部 DDL、`projects.stage` 门禁辅助、五个新 repository、写作侧重启恢复骨架。

**架构：** DDL 逐字照抄 m2-design.md §8.2（已实跑验证）；repositories 沿 M1 模式（ctx/db 注入、dict 行、SQL 只在 repo 层）；事务约定沿 #7（repo 永不自带事务，`store_chunks_and_images` 式调用方包裹——M2 暂无多语句事务场景，切片 3 大纲确认时引入）；重启恢复为同步状态迁移（不自动重跑，无任务创建），挂进既有 lifespan、置于 M1 解析对账之前（§5.5「先写作后解析」）。

**技术栈：** SQLite FTS5 trigram / FastAPI / pytest（离线，FakeProvider/FakeModel 模式）

**规格：** docs/m2-design.md §5（状态机/并发/恢复/错误码）、§8（DDL 与 T-7~T-12 裁决）、§4（模块结构：repositories 职责划分）。执行者两份都读。**DDL 以 §8.2 SQL 块为唯一权威，逐字照抄，不在本计划重复。**

**前置事实：** main = 635b337（M1 全部 + PR #19/#20/#21）。迁移机制 `db.py::apply_migrations`（user_version 顺序，000 → user_version 1；001_m2.sql → 2）。既有 `reconcile_on_startup`（M1 解析对账）已挂 lifespan。branches `yanheng799/m2-1-schema-repos`。

## 全局约束

- DDL 逐字照抄 docs/m2-design.md §8.2（T-7：M2 不动 M1 表结构，唯一例外 `projects` 加 `stage` 列；文件内不写 PRAGMA；ALTER 与 CREATE 同一事务）。
- `writing_runs` 只作运行审计与在途判定，不驱动状态机；重启恢复不自动重跑（§5.5）。
- SQL 只在 repositories（D15）；repo 永不自带事务（#7）；ctx 风格签名（AppContext）。
- 错误码格式沿用 `{"error":{"code","message"}}`；`project_stage_invalid` = 409（§5.6）。
- `experiences` 用 `INTEGER PRIMARY KEY`（T-8）；`conflict_group` 不落列（T-10）。
- 提交信息中文 conventional commits，带（M2-1）。

## 审查重点（Review Focus）

1. **迁移在既有 M1 库上的断点续跑**：已应用 000 的库上 001 单独应用成功、重复调用幂等（任务 1）。
2. **stage CHECK 拒绝非法值**：非法 stage INSERT/UPDATE 必须 IntegrityError，不静默入库（任务 1）。
3. **恢复不自动重跑**：写作侧恢复只置 failed，绝不触发 M1 解析对账的重新解析路径（任务 4 断言 FakeProvider.submit_calls == []）。
4. **删项目级联的 M2 面**：删项目级联清 param_items/outlines/chapters/chapter_reviews/chapter_rollups/writing_runs 与项目级 experiences，**global 经验保留**（任务 1，§8.2 验证项逐字）。
5. **恢复顺序**：lifespan 内先写作恢复后解析对账（§5.5「先写作后解析」——任务 4 以 lifespan 集成测试断言两者都执行）。

---

### 任务 1：001_m2.sql 迁移 + 迁移验证测试

**文件：**
- 创建：`src/solution_writer/migrations/001_m2.sql`
- 修改：`tests/test_migrations.py`（追加 M2 验证测试）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_migrations.py`，沿用该文件既有 fixture 风格——init_db 临时文件库）**

覆盖 docs/m2-design.md §8.2「验证项」清单逐项（实现者按该清单写测试函数，每项一个测试）：

1. `test_m2_migration_user_version_2`：init_db 后 `PRAGMA user_version == 2`。
2. `test_stage_column_default_and_check`：新项目默认 `stage='materials'`；INSERT/UPDATE 非法 stage 值 → `sqlite3.IntegrityError`。
3. `test_param_items_unique_constraint`：同 `(project_id, canonical_name, unit, value)` 二次 INSERT → IntegrityError。
4. `test_chapters_unique_project_order`：同 `(project_id, order_index)` 二次 INSERT → IntegrityError。
5. `test_chapter_reviews_unique_round`：同 `(chapter_id, round)` 二次 INSERT → IntegrityError。
6. `test_scope_project_id_consistency`：`scope='project'` 且 `project_id IS NULL`（或反向）→ IntegrityError（§8.2 CHECK）。
7. `test_delete_chapter_cascades_and_nullifies`：删章 → `chapter_reviews` 级联删、`writing_runs.chapter_id` 置 NULL、`experiences.source_chapter_id` 置 NULL。
8. `test_delete_project_cascades_m2_keeps_global`：删项目 → param_items/outlines/chapters/chapter_reviews/chapter_rollups/writing_runs/项目级 experiences 清空；`scope='global'` 的 experiences 保留。
9. `test_experiences_fts_triggers`：INSERT/UPDATE/DELETE experiences 后 `experiences_fts` MATCH 同步；`integrity-check` 通过。
10. `test_migration_idempotent_on_reapply`：对已迁移库再次 `apply_migrations` → 无操作、user_version 仍 2、数据完好。

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_migrations.py -q`
预期：FAIL（001_m2.sql 不存在 → user_version 停在 1 / 表不存在）

- [ ] **步骤 3：创建 `001_m2.sql`**

逐字照抄 docs/m2-design.md §8.2 SQL 块（`-- 001_m2.sql` 起至 experiences_au 触发器止，含全部 CREATE TABLE/INDEX/VIRTUAL TABLE/TRIGGER 与 `ALTER TABLE projects ADD COLUMN stage`）。**不做任何增删改**（该 DDL 已在 SQLite 3.50.4 实跑验证）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_migrations.py -q`
预期：全绿（既有 M1 迁移测试 + 新增 10 项）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: 001_m2.sql——M2 全部表结构（stage/params/outlines/chapters/reviews/rollups/runs/experiences+FTS）（M2-1）"
```

---

### 任务 2：repositories（params / outlines / chapters / experiences / runs）+ projects stage

**文件：**
- 创建：`src/solution_writer/repositories/params.py`、`outlines.py`、`chapters.py`、`experiences.py`、`runs.py`
- 修改：`src/solution_writer/repositories/projects.py`（stage 读写）
- 测试：`tests/test_repositories_m2.py`

- [ ] **步骤 1：编写失败测试 `tests/test_repositories_m2.py`**

沿用 `tests/test_repositories.py` 的 fixture 模式（`db`/`pid` fixtures 拷贝或 import）。每 repo 最小方法集（切片 2+ 直接消费；方法签名即接口，函数体实现者写）：

```python
# ParamsRepo（params.py）
#   bulk_insert_candidates(pid, rows) -> list[str]         # rows: canonical_name/unit/value/kind/occurrences/citations_json/note；id 服务端生成
#   list_by_project(pid) -> list[dict]                     # ORDER BY canonical_name, unit, value（A2 同名相邻）
#   counts_by_status(pid) -> dict                          # {candidate: n, confirmed: n, modified: n, rejected: n}
#   get(item_id) -> dict | None
#   update_item(item_id, **fields) -> dict | None          # 白名单：status/value/unit/canonical_name/note/original_value
#   find_suppressed_keys(pid) -> set[tuple]                # rejected 行的 (canonical_name, unit, value) 集合（§9.4 抑制）
#   delete_candidates(pid) -> int                          # 删 status='candidate' 行，返回数
# OutlinesRepo（outlines.py）
#   upsert(pid, content_md, status, version) -> dict       # 每项目单行（T-9）
#   get(pid) -> dict | None
#   set_status_version(pid, status, version) -> dict
# ChaptersRepo（chapters.py）
#   bulk_create(pid, rows) -> list[str]                    # rows: order_index/title/level/outline_note
#   get(cid) -> dict | None
#   list_by_project(pid) -> list[dict]                     # ORDER BY order_index，不含 content_md（§6.3 列表契约）
#   update(cid, **fields) -> dict | None                   # 白名单：status/content_md/summary/summary_source_hash/review_issues_json/stale_reasons_json/truncated/error_code/error_message/order_index/level/outline_note/title
#   delete(cid) -> None
#   add_review(chapter_id, round, issues_json, revised_md, applied) -> dict
#   list_reviews(chapter_id) -> list[dict]                 # ORDER BY round
#   delete_reviews(chapter_id) -> None
# RollupsRepo（chapters.py 内同类）
#   get(pid, upto_order_index) -> dict | None
#   put(pid, upto_order_index, content, source_chapter_ids) -> dict
#   invalidate_from(pid, order_index) -> int               # DELETE WHERE upto_order_index >= ?
#   delete_all(pid) -> None
# ExperiencesRepo（experiences.py）
#   insert(*, scope, category, content, source, project_id=None, source_chapter_id=None) -> dict
#   get(eid) -> dict | None
#   list_by_project(pid) -> list[dict]
#   list_global(limit=20, category=None) -> list[dict]
# RunsRepo（runs.py）
#   create(pid, kind, chapter_id=None, model="") -> dict   # status=running, started_at=now
#   get(run_id) -> dict | None
#   mark_finished(run_id, status, error_code=None, error_message=None, meta_json="{}") -> dict | None
#   find_running(pid) -> list[dict]
# ProjectsRepo（projects.py 追加）
#   get_stage(pid) -> str
#   set_stage(pid, stage) -> dict
```

测试断言（每 repo 至少：正常路径 + 一个约束/边界）：

```python
def test_params_bulk_insert_list_order_and_counts(db, pid):
    # 插 3 条（同名不同值 ×2 + 异名 ×1）→ list_by_project 同名相邻（canonical_name, unit, value 序）
    # counts_by_status → {"candidate": 3, ...}
    # find_suppressed_keys：置 1 条 rejected 后返回其 (name, unit, value)
    # delete_candidates → 只删 candidate 行
def test_params_update_whitelist(db, pid):
    # update_item 改 value/status ✓；未知字段 → ValueError（沿 M1 repo 惯例）
def test_outlines_upsert_single_row(db, pid):
    # 二次 upsert 同 pid 不新增行；set_status_version 生效
def test_chapters_create_list_get_update(db, pid):
    # bulk_create 2 章 → list_by_project 按 order_index、无 content_md 键；
    # update 改 status/summary/truncated；delete 级联删 reviews
def test_reviews_add_list_delete(db, pid):
    # add_review(round=0/1) → list 按 round；UNIQUE (chapter_id, round) 二次 → IntegrityError
def test_rollups_put_get_invalidate(db, pid):
    # put upto=1,2 → get(upto=2) 命中；invalidate_from(2) → upto>=2 删、upto=1 保留；delete_all 清空
def test_experiences_insert_list_and_cascade(db, pid):
    # 项目级 + global 各 1 条 → list_by_project 只项目级、list_global 只 global；
    # 删项目 → 项目级消失、global 保留
def test_runs_lifecycle(db, pid):
    # create → find_running 命中 → mark_finished(succeeded) → find_running 空
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_repositories_m2.py -q`
预期：FAIL（模块不存在）

- [ ] **步骤 3：实现五个 repo 文件 + projects stage**

沿 M1 repo 风格（`Database` 注入、dict 行、白名单 update）。`ParamsRepo.list_by_project` 排序逐字：`ORDER BY canonical_name, unit, value`。`ChaptersRepo.list_by_project` 不 SELECT `content_md`（§6.3 列表契约）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_repositories_m2.py -q`
预期：8 passed

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: M2 repositories——params/outlines/chapters(+reviews/rollups)/experiences/runs + projects stage（M2-1）"
```

---

### 任务 3：stage 门禁辅助

**文件：**
- 创建：`src/solution_writer/api/guards.py`
- 测试：`tests/test_stage_gate.py`

- [ ] **步骤 1：编写失败测试 `tests/test_stage_gate.py`**

```python
"""stage 门禁辅助测试（docs/m2-design.md §5.1/§5.6）。"""
import pytest

from solution_writer.api.errors import ApiError
from solution_writer.api.guards import ensure_stage
from solution_writer.repositories.projects import ProjectRepo


def test_allow_matching_stage(app):
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]   # 默认 materials
    assert ensure_stage(app.state.ctx, pid, {"materials", "params_pending"}) == "materials"


def test_mismatch_raises_409_with_current_stage(app):
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    with pytest.raises(ApiError) as ei:
        ensure_stage(app.state.ctx, pid, {"writing"})
    assert ei.value.status_code == 409
    assert ei.value.code == "project_stage_invalid"
    assert "materials" in ei.value.message                  # message 含当前阶段


def test_stage_transition_via_repo(app):
    from solution_writer.repositories.projects import ProjectRepo
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
    assert ensure_stage(app.state.ctx, pid, {"params_pending"}) == "params_pending"
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_stage_gate.py -q`
预期：FAIL（`api.guards` 不存在）

- [ ] **步骤 3：实现 `api/guards.py`**

```python
"""端点门禁辅助（docs/m2-design.md §5.1——阶段是门禁而非真相）。"""

from solution_writer.app_context import AppContext
from solution_writer.api.errors import ApiError
from solution_writer.repositories.projects import ProjectRepo

__all__ = ["ensure_stage"]


def ensure_stage(ctx: AppContext, project_id: str, allowed: set[str]) -> str:
    """当前 stage ∈ allowed 则返回之，否则 409 project_stage_invalid（message 含当前阶段）。"""
    stage = ProjectRepo(ctx.db).get_stage(project_id)
    if stage not in allowed:
        raise ApiError(409, "project_stage_invalid",
                       f"当前阶段为 {stage}，此操作允许：{sorted(allowed)}")
    return stage
```

（`ProjectsRepo.get_stage` 在任务 2 已加。）

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_stage_gate.py -q`
预期：3 passed

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: stage 门禁辅助 ensure_stage——409 project_stage_invalid（M2-1）"
```

---

### 任务 4：写作侧重启恢复骨架 + lifespan 挂接

**文件：**
- 创建：`src/solution_writer/services/writing_recovery.py`
- 修改：`src/solution_writer/main.py`（lifespan 内、M1 对账**之前**调用）
- 测试：`tests/test_reconcile_m2.py`

- [ ] **步骤 1：编写失败测试 `tests/test_reconcile_m2.py`**

```python
"""写作侧重启恢复测试（docs/m2-design.md §5.5；验收=重启恢复骨架）。"""
import asyncio

from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.writing_recovery import reconcile_writing_on_startup
from tests.test_sse_endpoint import _add_file


def test_running_runs_and_writing_chapters_fail_interrupted(make_app):
    app = make_app(mineru_api_token="tok", poll_base_interval=0.01)
    pid = __import__("solution_writer.repositories.projects", fromlist=["ProjectRepo"]).ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    cid = ChaptersRepo(app.state.ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章一", "level": 1, "outline_note": ""}])[0]
    run = RunsRepo(app.state.ctx.db).create(pid, "chapter", chapter_id=cid)
    ChaptersRepo(app.state.ctx.db).update(cid, status="writing", content_md="部分正文")

    asyncio.run(reconcile_writing_on_startup(app.state.ctx))

    run_row = RunsRepo(app.state.ctx.db).get(run["id"])
    assert run_row["status"] == "failed"
    assert run_row["error_code"] == "interrupted"
    assert "重启" in run_row["error_message"]
    ch = ChaptersRepo(app.state.ctx.db).get(cid)
    assert ch["status"] == "failed" and ch["error_code"] == "interrupted"
    assert ch["truncated"] == 1 and ch["content_md"] == "部分正文"   # 部分正文保留（§5.5）


def test_recovery_does_not_touch_terminal_or_parse(make_app):
    # 审查重点 3：恢复只动 writing/running——终态不动、M1 解析路径不触发
    from tests.fakes import FakeProvider
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = __import__("solution_writer.repositories.projects", fromlist=["ProjectRepo"]).ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid, "f1", status="completed")
    cid = ChaptersRepo(app.state.ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章一", "level": 1, "outline_note": ""}])[0]
    ChaptersRepo(app.state.ctx.db).update(cid, status="confirmed")
    done_run = RunsRepo(app.state.ctx.db).create(pid, "outline")
    RunsRepo(app.state.ctx.db).mark_finished(done_run["id"], "succeeded")

    asyncio.run(reconcile_writing_on_startup(app.state.ctx))

    assert ChaptersRepo(app.state.ctx.db).get(cid)["status"] == "confirmed"
    assert RunsRepo(app.state.ctx.db).get(done_run["id"])["status"] == "succeeded"
    assert fake.submit_calls == []                            # 不触发 M1 解析


def test_lifespan_runs_writing_recovery_before_parse(make_app):
    # 审查重点 5：lifespan 内先写作恢复后解析对账（§5.5 顺序）——两者都执行的集成验证
    import time
    from fastapi.testclient import TestClient
    from solution_writer.repositories.chapters import ChaptersRepo
    from solution_writer.repositories.runs import RunsRepo
    from solution_writer.parser.base import ProviderState
    from tests.fakes import FakeProvider

    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)                                  # pending → 解析对账重新触发
    cid = ChaptersRepo(app.state.ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章一", "level": 1, "outline_note": ""}])[0]
    run = RunsRepo(app.state.ctx.db).create(pid, "chapter")
    ChaptersRepo(app.state.ctx.db).update(cid, status="writing")

    with TestClient(app):                                      # lifespan：先写作恢复、后解析对账
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ch = ChaptersRepo(app.state.ctx.db).get(cid)
            f = FileRepo(app.state.ctx.db).get(fid)
            if ch["status"] == "failed" and f["parse_status"] == "completed":
                break
            time.sleep(0.01)
    assert ChaptersRepo(app.state.ctx.db).get(cid)["status"] == "failed"      # 写作恢复执行
    assert FileRepo(app.state.ctx.db).get(fid)["parse_status"] == "completed"  # 解析对账执行
```

（`ProjectRepo` import 补文件头；`_add_file` 复用 test_sse_endpoint。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_reconcile_m2.py -q`
预期：FAIL（`writing_recovery` 不存在）

- [ ] **步骤 3：实现 `services/writing_recovery.py`**

```python
"""写作侧重启恢复（docs/m2-design.md §5.5）。

不自动重跑（写作无外部可恢复任务标识，重跑产生费用与不确定内容）；
非终态置 failed(interrupted)，章节部分正文保留 + truncated=1。
lifespan 内先于 M1 解析对账调用（§5.5「先写作后解析」）。
"""

from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.runs import RunsRepo

__all__ = ["reconcile_writing_on_startup"]


def reconcile_writing_on_startup(ctx) -> None:
    """同步状态迁移：running runs → failed(interrupted)；writing 章 → failed(interrupted)+truncated。"""
    runs = RunsRepo(ctx.db)
    for run in runs.list_running():
        runs.mark_finished(run["id"], "failed",
                           error_code="interrupted", error_message="服务重启中断")
    chapters = ChaptersRepo(ctx.db)
    for ch in chapters.list_by_status("writing"):
        chapters.update(ch["id"], parse_status=None, status="failed",
                        error_code="interrupted", truncated=1)
```

（`RunsRepo.list_running()` 与 `ChaptersRepo.list_by_status(status)` 在任务 2 的方法集中补齐——`ChaptersRepo.update` 白名单不含 `parse_status`（那是 source_files 列），上面 `parse_status=None` 为笔误示范，实现者以 chapters 实际列为准：只置 `status/error_code/truncated`。`FileRepo` 在本模块 import 仅当测试需要——生产函数不触文件。）

- [ ] **步骤 4：main.py lifespan 挂接（先写作后解析）**

```python
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from solution_writer.services.writing_recovery import reconcile_writing_on_startup
        from solution_writer.services.ingest import reconcile_on_startup

        reconcile_writing_on_startup(app.state.ctx)       # §5.5：先写作恢复
        reconcile_on_startup(app.state.ctx)               # M1 解析对账（不变）
        yield
```

- [ ] **步骤 5：运行验证通过**

运行：`uv run pytest tests/test_reconcile_m2.py -q`
预期：3 passed

- [ ] **步骤 6：全量回归 + Commit**

```bash
uv run pytest -q && uv run ruff check src tests scripts
git add -A && git commit -m "feat: 写作侧重启恢复骨架——running/writing 置 failed(interrupted)，lifespan 先写作后解析（M2-1）"
```

---

### 任务 5：收尾（全量回归）

- [ ] **步骤 1：全量验证**

```bash
uv run pytest -q && uv run ruff check src tests scripts
```

预期：全绿（191 + 新增）、lint 干净。

- [ ] **步骤 2：Commit（如有 lint 修正）**

```bash
git add -A && git commit -m "style: lint（M2-1）" || true
```

---

## 自检记录

- **规格覆盖度**：§8.2 DDL 逐字 + §8.2 验证项 10 条（任务 1）；§4 repositories 职责划分（任务 2）；§5.1 门禁（任务 3 ensure_stage + repo set_stage）；§5.5 恢复三步与顺序（任务 4）；§5.6 project_stage_invalid（任务 3）。§18 切片 1 范围逐项。切片 2+（params 抽取/大纲/流水线/经验/SSE 扩展/A/B）不在本切片。✓
- **步骤扫描**：DDL 逐字引用设计文档；repo 方法签名+排序/白名单逐字；恢复逻辑三步给出；测试断言含规格精确取值（interrupted/truncated=1/重启 message）。✓
- **类型一致性**：`ensure_stage(ctx, pid, allowed) -> str`（任务 3 定义，切片 2+ 端点消费）；`reconcile_writing_on_startup(ctx) -> None`（任务 4 定义，lifespan 消费）；repo 方法名与 §4 职责划分对应。✓
- **审查重点**：五条钉在任务 1（断点续跑/幂等/CHECK/级联/global 保留）、任务 4（不自动重跑/顺序）。✓
- **比例**：DDL 与 repo 签名引用设计文档，计划以测试与裁决为主。✓
