"""切片 7：recheck / recheck-all（docs/m2-design.md §6.3；裁决 7/8）。"""
import json

import pytest
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from tests.fakes_model import FakeModel

_REASON = {"param_id": "p1", "name": "工期", "old_value": "90",
           "new_value": "120", "detected_at": "t0"}


def _drain(q):
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    return events


def _setup(make_app, stage="writing", statuses=("stale", "stale", "confirmed")):
    app = make_app(model_factory=lambda purpose: FakeModel(script=[]),
                   dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1}
        for i in range(1, len(statuses) + 1)])
    for cid, status in zip(ids, statuses):
        fields = {"status": status, "content_md": f"正文 {cid}"}
        if status == "stale":
            fields["stale_reasons_json"] = json.dumps([_REASON])
        ChaptersRepo(ctx.db).update(cid, **fields)
    return app, ctx, pid, ids


# ── 单章 recheck ─────────────────────────────────────


def test_recheck_stale_chapter_confirms_and_clears(make_app):
    app, ctx, pid, ids = _setup(make_app, stage="completed")
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/recheck")
    assert r.status_code == 200
    body = r.json()["chapter"]
    assert body["id"] == ids[0] and body["status"] == "confirmed"
    assert body["stale_reasons"] == []
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"   # 不回退不推进
    events = _drain(q)
    unsubscribe(ctx, pid, q)
    assert ("chapter.rechecked", {"chapter_ids": [ids[0]], "batch": False}) in events


@pytest.mark.parametrize("status", ["confirmed", "awaiting_confirm", "pending",
                                    "writing", "failed"])
def test_recheck_non_stale_409(make_app, status):
    app, _ctx, pid, ids = _setup(make_app, statuses=(status,))
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/recheck")
    assert r.status_code == 409 and r.json()["error"]["code"] == "chapter_not_stale"


def test_recheck_404_and_stage_gate(make_app):
    app, ctx, pid, ids = _setup(make_app, stage="params_pending")
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/recheck")
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_stage_invalid"
    ProjectRepo(ctx.db).set_stage(pid, "writing")
    assert client.post(f"/api/projects/{pid}/chapters/nope/recheck").status_code == 404
    assert client.post("/api/projects/nope/chapters/x/recheck").status_code == 404


def test_recheck_cross_project_404(make_app):
    app, ctx, _pid, ids = _setup(make_app)
    other = ProjectRepo(ctx.db).create("Q")["id"]
    ProjectRepo(ctx.db).set_stage(other, "writing")
    r = TestClient(app).post(f"/api/projects/{other}/chapters/{ids[0]}/recheck")
    assert r.status_code == 404


# ── 批量 recheck-all ─────────────────────────────────


def test_recheck_all_only_stale_and_event(make_app):
    app, ctx, pid, ids = _setup(make_app)
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/recheck-all",
                             json={"confirm": True})
    assert r.status_code == 200 and r.json() == {"rechecked": 2}
    rows = ChaptersRepo(ctx.db).list_by_project(pid)
    assert all(r["status"] == "confirmed" for r in rows)
    assert all(json.loads(r["stale_reasons_json"]) == [] for r in rows)
    events = _drain(q)
    unsubscribe(ctx, pid, q)
    assert ("chapter.rechecked",
            {"chapter_ids": ids[:2], "batch": True}) in events


def test_recheck_all_requires_confirm_true(make_app):
    app, ctx, pid, ids = _setup(make_app)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/recheck-all",
                    json={"confirm": False})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post(f"/api/projects/{pid}/chapters/recheck-all", json={})
    assert r.status_code == 422
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "stale"


def test_recheck_all_zero_stale_no_event(make_app):
    app, ctx, pid, _ids = _setup(make_app, statuses=("confirmed",))
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/recheck-all",
                             json={"confirm": True})
    assert r.status_code == 200 and r.json() == {"rechecked": 0}
    events = _drain(q)
    unsubscribe(ctx, pid, q)
    assert not any(e == "chapter.rechecked" for e, _ in events)


def test_recheck_all_stage_gate_and_404(make_app):
    app, _ctx, pid, _ids = _setup(make_app, stage="outline_pending")
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/chapters/recheck-all",
                    json={"confirm": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_stage_invalid"
    r = client.post("/api/projects/nope/chapters/recheck-all",
                    json={"confirm": True})
    assert r.status_code == 404