"""大纲确认七步单事务测试（docs/m2-design.md §10.3；审查重点 1/2/4/5）。"""
import pytest

from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.projects import ProjectRepo

MD3 = "# 1 概述\n要点一。\n\n# 2 架构\n要点二。\n\n# 3 计划\n要点三。\n"


@pytest.fixture()
def env(make_app):
    """app + client + pid（stage=outline_pending）+ 已 upsert 的 draft 大纲 MD3。"""
    from fastapi.testclient import TestClient

    app = make_app()
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "outline_pending")
    OutlinesRepo(ctx.db).upsert(pid, MD3, "draft", 1)
    return app, TestClient(app), pid


def _confirm(client, pid):
    return client.post(f"/api/projects/{pid}/outline/confirm")


def _chapters(app, pid):
    return ChaptersRepo(app.state.ctx.db).list_by_project(pid)


def test_first_confirm_creates_chapters_and_stage(env):
    app, client, pid = env
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == 2                      # 确认 +1（§5.4）
    assert body["created"] == 3 and body["kept"] == 0 and body["deleted"] == 0
    assert [(c["order_index"], c["title"], c["status"]) for c in body["chapters"]] == [
        (1, "1 概述", "pending"), (2, "2 架构", "pending"), (3, "3 计划", "pending")]
    row = OutlinesRepo(app.state.ctx.db).get(pid)
    assert row["status"] == "confirmed" and row["version"] == 2
    assert ProjectRepo(app.state.ctx.db).get_stage(pid) == "writing"   # §5.1


def test_first_confirm_sse_events(env):
    app, client, pid = env
    from solution_writer.events import subscribe
    q = subscribe(app.state.ctx, pid)
    _confirm(client, pid)
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    kinds = [e[0] for e in events]
    assert "outline.confirmed" in kinds and "project.stage" in kinds
    conf = next(p for e, p in events if e == "outline.confirmed")
    assert conf == {"version": 2, "created": 3, "kept": 0, "deleted": 0}


def test_reconfirm_keeps_confirmed_content(env):
    # 审查重点 1：同名同序章的正文/摘要/状态在再确认后原样保留
    app, client, pid = env
    _confirm(client, pid)
    ch1 = _chapters(app, pid)[0]
    ChaptersRepo(app.state.ctx.db).update(
        ch1["id"], status="confirmed", content_md="正文X", summary="摘要Y",
        summary_source_hash="h1")
    edited = MD3.replace("要点一。", "要点一改。")     # note 变、标题不变
    client.put(f"/api/projects/{pid}/outline", json={"content_md": edited})
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    assert resp.json()["kept"] == 3 and resp.json()["created"] == 0
    ch1_after = _chapters(app, pid)[0]
    assert ch1_after["id"] == ch1["id"]
    row = ChaptersRepo(app.state.ctx.db).get(ch1["id"])
    assert row["status"] == "confirmed" and row["content_md"] == "正文X"
    assert row["summary"] == "摘要Y" and row["summary_source_hash"] == "h1"


def test_reconfirm_add_new_chapter_pending(env):
    app, client, pid = env
    _confirm(client, pid)
    client.put(f"/api/projects/{pid}/outline",
               json={"content_md": MD3 + "\n# 4 新章\n新要点。\n"})
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    body = resp.json()
    assert body["created"] == 1 and body["kept"] == 3
    assert body["chapters"][-1]["title"] == "4 新章"
    assert body["chapters"][-1]["status"] == "pending"
    assert ProjectRepo(app.state.ctx.db).get_stage(pid) == "writing"   # 保持


def test_reconfirm_delete_confirmed_409_rollback(env):
    # 审查重点 4：409 整事务回滚（version/chapters 均不变）
    app, client, pid = env
    _confirm(client, pid)
    ch2 = _chapters(app, pid)[1]
    ChaptersRepo(app.state.ctx.db).update(ch2["id"], status="confirmed")
    before = OutlinesRepo(app.state.ctx.db).get(pid)
    reduced = "# 1 概述\n要点一。\n\n# 3 计划\n要点三。\n"      # 删了 confirmed 的 2 章
    client.put(f"/api/projects/{pid}/outline", json={"content_md": reduced})
    resp = _confirm(client, pid)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "outline_conflict"
    assert "2 架构" in resp.json()["error"]["message"]
    after = OutlinesRepo(app.state.ctx.db).get(pid)
    assert after["version"] == before["version"]          # 回滚：version 未增
    assert len(_chapters(app, pid)) == 3                  # 回滚：章数不变


def test_reconfirm_rename_confirmed_409(env):
    app, client, pid = env
    _confirm(client, pid)
    ch1 = _chapters(app, pid)[0]
    ChaptersRepo(app.state.ctx.db).update(ch1["id"], status="confirmed")
    renamed = MD3.replace("# 1 概述", "# 1 概述改")
    client.put(f"/api/projects/{pid}/outline", json={"content_md": renamed})
    resp = _confirm(client, pid)
    assert resp.status_code == 409                        # 裁决 2：改标题=删除+新增
    assert resp.json()["error"]["code"] == "outline_conflict"


def test_reconfirm_reorder_confirmed_409(env):
    app, client, pid = env
    _confirm(client, pid)
    repo = ChaptersRepo(app.state.ctx.db)
    for c in _chapters(app, pid)[:2]:
        repo.update(c["id"], status="confirmed")
    reordered = ("# 2 架构\n要点二。\n\n# 1 概述\n要点一。\n\n# 3 计划\n要点三。\n")
    client.put(f"/api/projects/{pid}/outline", json={"content_md": reordered})
    resp = _confirm(client, pid)
    assert resp.status_code == 409                        # 裁决 1a：相对顺序
    assert resp.json()["error"]["code"] == "outline_conflict"


def test_writing_stage_insert_before_existing_409(env):
    # 裁决 1b：writing 阶段新章只允许末尾追加
    _app, client, pid = env
    _confirm(client, pid)
    inserted = "# 0 前插新章\n新要点。\n\n" + MD3
    client.put(f"/api/projects/{pid}/outline", json={"content_md": inserted})
    resp = _confirm(client, pid)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "outline_conflict"


def test_duplicate_titles_matched_by_occurrence(env):
    # 审查重点 5：两个「小结」按出现序各自匹配不串位
    app, client, pid = env
    dup_md = "# 小结\n甲。\n\n# 中间\n乙。\n\n# 小结\n丙。\n"
    client.put(f"/api/projects/{pid}/outline", json={"content_md": dup_md})
    assert _confirm(client, pid).status_code == 200
    chs = _chapters(app, pid)
    first = chs[0]
    ChaptersRepo(app.state.ctx.db).update(first["id"], status="confirmed",
                                          content_md="第一小结正文")
    edited = dup_md.replace("甲。", "甲改。")
    client.put(f"/api/projects/{pid}/outline", json={"content_md": edited})
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    chs2 = _chapters(app, pid)
    assert chs2[0]["id"] == first["id"]                   # 第一个小结仍在位置 1
    assert ChaptersRepo(app.state.ctx.db).get(first["id"])["content_md"] == "第一小结正文"
    assert chs2[2]["title"] == "小结" and chs2[2]["id"] != first["id"]


def test_reorder_pending_chapters_ok(env):
    # 审查重点 2 + 裁决 1c：pending 章重排允许；偏移重排不撞 UNIQUE
    app, client, pid = env
    _confirm(client, pid)
    reversed_md = ("# 3 计划\n要点三。\n\n# 2 架构\n要点二。\n\n# 1 概述\n要点一。\n")
    client.put(f"/api/projects/{pid}/outline", json={"content_md": reversed_md})
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    chs = _chapters(app, pid)
    assert [(c["order_index"], c["title"]) for c in chs] == [
        (1, "3 计划"), (2, "2 架构"), (3, "1 概述")]


def test_delete_pending_chapter_silent(env):
    _app, client, pid = env
    _confirm(client, pid)
    reduced = "# 1 概述\n要点一。\n\n# 3 计划\n要点三。\n"     # 删 pending 的 2 章
    client.put(f"/api/projects/{pid}/outline", json={"content_md": reduced})
    resp = _confirm(client, pid)
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 1 and resp.json()["kept"] == 2


def test_structural_change_clears_rollups(env):
    # 裁决 3：结构变化（新增章）→ rollup 全删
    app, client, pid = env
    _confirm(client, pid)
    RollupsRepo(app.state.ctx.db).put(pid, 2, "压缩摘要", ["c1", "c2"])
    client.put(f"/api/projects/{pid}/outline",
               json={"content_md": MD3 + "\n# 4 新章\n要点。\n"})
    assert _confirm(client, pid).status_code == 200
    assert RollupsRepo(app.state.ctx.db).get(pid, 2) is None


def test_confirm_empty_md_422(env):
    app, client, pid = env
    client.put(f"/api/projects/{pid}/outline", json={"content_md": "   "})
    # PUT 已挡空（422）；直接改库模拟空大纲再确认
    OutlinesRepo(app.state.ctx.db).upsert(pid, "  ", "draft", 5)
    resp = _confirm(client, pid)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "outline_empty"


def test_confirm_gate_stage(env):
    app, client, pid = env
    ProjectRepo(app.state.ctx.db).set_stage(pid, "materials")
    resp = _confirm(client, pid)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "project_stage_invalid"


def test_completed_stage_append_reverts_to_writing(env):
    # 裁决 4：completed 且新增章 → 回落 writing + SSE project.stage
    app, client, pid = env
    _confirm(client, pid)
    repo = ChaptersRepo(app.state.ctx.db)
    for c in _chapters(app, pid):
        repo.update(c["id"], status="confirmed")
    ProjectRepo(app.state.ctx.db).set_stage(pid, "completed")
    from solution_writer.events import subscribe
    q = subscribe(app.state.ctx, pid)
    client.put(f"/api/projects/{pid}/outline",
               json={"content_md": MD3 + "\n# 4 新章\n要点。\n"})
    resp = _confirm(client, pid)
    assert resp.status_code == 200 and resp.json()["created"] == 1
    assert ProjectRepo(app.state.ctx.db).get_stage(pid) == "writing"
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert ("project.stage", {"stage": "writing"}) in events


# ── 审查修复轮（I-1/M-2/M-3/M-7）──────────────────────


def test_confirm_blocked_while_generate_running(env):
    # 审查修复 I-1②：生成在途（持项目锁）时 confirm → 409 project_busy
    import asyncio

    app, client, pid = env
    ctx = app.state.ctx

    async def scenario():
        from solution_writer.services.ingest import get_project_lock
        lock = get_project_lock(ctx, pid)
        await lock.acquire()                        # 模拟生成协程持锁
        try:
            resp = await asyncio.to_thread(
                client.post, f"/api/projects/{pid}/outline/confirm")
            return resp
        finally:
            lock.release()

    resp = asyncio.run(scenario())
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "project_busy"


def test_reconfirm_updates_outline_note(env):
    # 审查修复 M-7：计划要求断言 outline_note 更新（此前只断言保留侧）
    app, client, pid = env
    _confirm(client, pid)
    ch1 = _chapters(app, pid)[0]
    edited = MD3.replace("要点一。", "要点一改。")
    client.put(f"/api/projects/{pid}/outline", json={"content_md": edited})
    assert _confirm(client, pid).status_code == 200
    assert ChaptersRepo(app.state.ctx.db).get(ch1["id"])["outline_note"] == "要点一改。"


def test_put_after_confirm_back_to_draft_same_version(env):
    # 审查修复 M-7：confirmed(v2) → PUT → draft、version 保持 2（§5.4）
    _app, client, pid = env
    _confirm(client, pid)                           # confirmed v2
    resp = client.put(f"/api/projects/{pid}/outline",
                      json={"content_md": MD3 + "\n# 4 章\n要点。\n"})
    body = resp.json()
    assert body["status"] == "draft" and body["version"] == 2


def test_conflict_rollback_keeps_rollups(env):
    # 审查修复 M-7：409 回滚断言 rollups 不变（审查重点 4 原文三对象）
    app, client, pid = env
    _confirm(client, pid)
    ch2 = _chapters(app, pid)[1]
    ChaptersRepo(app.state.ctx.db).update(ch2["id"], status="confirmed")
    RollupsRepo(app.state.ctx.db).put(pid, 1, "缓存", ["c1"])
    reduced = "# 1 概述\n要点一。\n\n# 3 计划\n要点三。\n"
    client.put(f"/api/projects/{pid}/outline", json={"content_md": reduced})
    assert _confirm(client, pid).status_code == 409
    assert RollupsRepo(app.state.ctx.db).get(pid, 1)["content"] == "缓存"


def test_put_empty_string_422_outline_empty(env):
    # 审查修复 M-3：空串与纯空白统一 outline_empty（不再 validation_error）
    _app, client, pid = env
    resp = client.put(f"/api/projects/{pid}/outline", json={"content_md": ""})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "outline_empty"
