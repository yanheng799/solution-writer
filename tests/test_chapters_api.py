"""章节 API 测试（docs/m2-design.md §6.3/§5.3/§5.6；TestClient + FakeModel）。"""

import asyncio
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.ingest import get_project_lock
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _setup(make_app, fake=None, stage="writing", n=2, **overrides):
    fake = fake if fake is not None else FakeModel(script=[])
    kw = {"dashscope_api_key": "ds-tok"}
    kw.update(overrides)
    app = make_app(model_factory=lambda purpose: fake, **kw)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1} for i in range(1, n + 1)])
    return app, ctx, pid, ids


# ------------------------------------------------------------ 列表 / 详情


def test_list_and_detail_shape(make_app):
    app, ctx, pid, ids = _setup(make_app)
    ChaptersRepo(ctx.db).update(ids[0], content_md="# 章1\n正文", summary="摘要",
                                status="awaiting_confirm")
    client = TestClient(app)
    items = client.get(f"/api/projects/{pid}/chapters").json()["items"]
    assert [i["id"] for i in items] == ids
    assert items[0]["word_count"] > 0 and "content_md" not in items[0]
    detail = client.get(f"/api/projects/{pid}/chapters/{ids[0]}").json()
    assert detail["content_md"] == "# 章1\n正文" and detail["reviews"] == []
    assert client.get(f"/api/projects/{pid}/chapters/nope").status_code == 404
    assert client.get("/api/projects/nope/chapters").status_code == 404


# ------------------------------------------------------------ generate 门禁


def test_generate_stage_gate_and_503(make_app):
    app, _ctx, pid, ids = _setup(make_app, stage="materials")
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/generate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "project_stage_invalid"

    app2, _ctx2, pid2, ids2 = _setup(make_app, dashscope_api_key="")
    r2 = TestClient(app2).post(f"/api/projects/{pid2}/chapters/{ids2[0]}/generate")
    assert r2.status_code == 503
    assert r2.json()["error"]["code"] == "model_unavailable"


def test_generate_confirmed_and_out_of_order(make_app):
    app, ctx, pid, ids = _setup(make_app)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[1]}/generate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "chapter_out_of_order"
    assert "章1" in r.json()["error"]["message"]
    ChaptersRepo(ctx.db).update(ids[0], status="confirmed")
    ChaptersRepo(ctx.db).update(ids[1], status="confirmed")
    r2 = client.post(f"/api/projects/{pid}/chapters/{ids[1]}/generate")
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "chapter_confirmed"


def test_generate_busy_run_and_locked_project(make_app):
    app, ctx, pid, ids = _setup(make_app)
    RunsRepo(ctx.db).create(pid, "chapter", chapter_id=ids[0])
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/generate")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "chapter_busy"

    app2, ctx2, pid2, ids2 = _setup(make_app)
    asyncio.run(get_project_lock(ctx2, pid2).acquire())      # 模拟解析在途
    r2 = TestClient(app2).post(f"/api/projects/{pid2}/chapters/{ids2[0]}/generate")
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "project_busy"


def test_generate_target_chars_validation_and_persistence(make_app):
    fake = FakeModel(script=[_resp("正文"), _resp('{"issues":[]}'), _resp("摘要")])
    app, ctx, pid, ids = _setup(make_app, fake)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/generate",
                    json={"target_chars": 0})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"
    r2 = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/generate",
                     json={"target_chars": 900, "rewrite_instruction": "长" * 1500})
    assert r2.status_code == 202
    body = r2.json()
    assert body["kind"] == "chapter" and body["chapter_id"] == ids[0]
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["target_chars"] == 900
    assert row["status"] == "awaiting_confirm"               # BackgroundTask 已直接 await
    meta = json.loads(RunsRepo(ctx.db).get(body["run_id"])["meta_json"])
    assert len(meta["rewrite_instruction"]) == 1000          # 截断 1000 字


def test_generate_completed_stage_reopens_writing(make_app):
    fake = FakeModel(script=[_resp("正文"), _resp('{"issues":[]}'), _resp("摘要")])
    app, ctx, pid, ids = _setup(make_app, fake, stage="completed")
    ChaptersRepo(ctx.db).update(ids[0], status="stale")
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/generate")
    assert r.status_code == 202
    assert ProjectRepo(ctx.db).get_stage(pid) == "writing"
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert ("project.stage", {"stage": "writing"}) in events


# ------------------------------------------------------------ confirm


def test_confirm_adopt_current_and_stage_completed(make_app):
    app, ctx, pid, ids = _setup(make_app, n=1)
    ChaptersRepo(ctx.db).update(ids[0], content_md="正文", status="awaiting_confirm")
    q = subscribe(ctx, pid)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 200
    body = r.json()
    assert body["chapter"]["status"] == "confirmed"
    assert body["summary_regenerated"] is False
    assert body["experience_run_id"] is None                 # 切片 6 接入
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert ("chapter.confirmed", {"chapter_id": ids[0], "edited": False,
                                  "summary_regenerated": False}) in events
    assert ("project.stage", {"stage": "completed"}) in events


def test_confirm_edited_regenerates_summary_and_clears_stale(make_app):
    fake = FakeModel(script=[_resp("结论：新摘要。"),
                             _resp('{"experiences":[]}')])   # 切片 6：编辑确认附带提炼
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(
        ids[0], content_md="旧正文", summary="旧摘要", summary_source_hash="old",
        status="stale", stale_reasons_json=json.dumps([{"name": "工期"}]))
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                    json={"content_md": "新正文"})
    assert r.status_code == 200
    body = r.json()
    assert body["summary_regenerated"] is True
    assert body["chapter"]["summary"] == "结论：新摘要。"
    assert body["chapter"]["summary_stale"] is False
    assert body["chapter"]["stale_reasons"] == []
    assert body["experience_run_id"] is not None
    assert len(fake.calls) == 2                              # 摘要重算 + 经验提炼


def test_confirm_reconfirm_confirmed_chapter(make_app):
    fake = FakeModel(script=[_resp("摘要")])
    app, ctx, pid, ids = _setup(make_app, fake, stage="completed")
    ChaptersRepo(ctx.db).update(ids[0], content_md="正文", status="confirmed")
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                             json={"content_md": "编辑后正文"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["content_md"] == "编辑后正文"


def test_confirm_status_gates_and_busy(make_app):
    app, ctx, pid, ids = _setup(make_app)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "chapter_not_confirmable"   # pending
    ChaptersRepo(ctx.db).update(ids[0], status="writing")
    r2 = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "chapter_busy"

    app2, ctx2, pid2, ids2 = _setup(make_app)
    ChaptersRepo(ctx2.db).update(ids2[0], status="awaiting_confirm")
    RunsRepo(ctx2.db).create(pid2, "chapter", chapter_id=ids2[1])
    r3 = TestClient(app2).post(f"/api/projects/{pid2}/chapters/{ids2[0]}/confirm")
    assert r3.status_code == 409
    assert r3.json()["error"]["code"] == "project_busy"


# ------------------------------------------------------------ 归属 / 摘要 / 阶段


def test_chapter_endpoints_check_project_ownership(make_app):
    # 跨项目 chapter_id → 404，且不触碰章节状态
    app, ctx, _pid, ids = _setup(make_app)
    other = ProjectRepo(ctx.db).create("Q")["id"]
    ProjectRepo(ctx.db).set_stage(other, "writing")
    client = TestClient(app)
    r = client.get(f"/api/projects/{other}/chapters/{ids[0]}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "chapter_not_found"
    assert client.post(f"/api/projects/{other}/chapters/{ids[0]}/generate"
                       ).status_code == 404
    assert client.post(f"/api/projects/{other}/chapters/{ids[0]}/confirm"
                       ).status_code == 404
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "pending"


def test_confirm_summary_failure_reports_not_regenerated(make_app):
    fake = FakeModel(script=[RuntimeError("summary down")])
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], content_md="旧正文", status="awaiting_confirm")
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                             json={"content_md": "新正文"})
    assert r.status_code == 200
    body = r.json()
    assert body["summary_regenerated"] is False
    assert body["chapter"]["summary_stale"] is True


def test_confirm_no_duplicate_project_stage_event(make_app):
    app, ctx, pid, ids = _setup(make_app, stage="completed", n=1)
    ChaptersRepo(ctx.db).update(ids[0], content_md="正文", status="confirmed")
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 200
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert [e for e, _ in events] == ["chapter.confirmed"]   # 阶段已是 completed → 不再推