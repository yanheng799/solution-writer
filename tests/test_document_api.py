"""切片 7：document 汇总（docs/m2-design.md §6.3；裁决 9）。"""
from fastapi.testclient import TestClient

from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from tests.fakes_model import FakeModel


def _setup(make_app, stage="completed", statuses=("confirmed", "confirmed")):
    app = make_app(model_factory=lambda purpose: FakeModel(script=[]),
                   dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1}
        for i in range(1, len(statuses) + 1)])
    for cid, status in zip(ids, statuses):
        ChaptersRepo(ctx.db).update(cid, status=status,
                                    content_md=f"# 章{cid[-1]}\n正文 {cid}")
    return app, ctx, pid, ids


def test_document_concatenates_in_order_without_extra_headings(make_app):
    app, ctx, pid, ids = _setup(make_app)
    ChaptersRepo(ctx.db).update(ids[0], content_md="# 甲\n正文A")
    ChaptersRepo(ctx.db).update(ids[1], content_md="## 乙\n正文B")
    r = TestClient(app).get(f"/api/projects/{pid}/document")
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/markdown; charset=utf-8"
    assert r.text == "# 甲\n正文A\n\n## 乙\n正文B"


def test_document_empty_content_chapter_kept_as_blank(make_app):
    app, ctx, pid, ids = _setup(make_app)
    ChaptersRepo(ctx.db).update(ids[0], content_md="")
    ChaptersRepo(ctx.db).update(ids[1], content_md="正文B")
    r = TestClient(app).get(f"/api/projects/{pid}/document")
    assert r.status_code == 200 and r.text == "\n\n正文B"


def test_document_409_lists_titles_and_statuses(make_app):
    app, _ctx, pid, _ids = _setup(make_app, statuses=("confirmed", "stale", "pending"))
    r = TestClient(app).get(f"/api/projects/{pid}/document")
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "chapters_not_confirmed"
    assert "章2" in err["message"] and "stale" in err["message"]
    assert "章3" in err["message"] and "pending" in err["message"]
    assert "章1" not in err["message"]


def test_document_empty_project_409(make_app):
    """审查修复：无章节时提示不再说「存在未确认章节」。"""
    app, _ctx, pid, _ids = _setup(make_app, statuses=())
    r = TestClient(app).get(f"/api/projects/{pid}/document")
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "chapters_not_confirmed"
    assert "暂无章节" in err["message"]
    assert "存在未确认章节" not in err["message"]


def test_document_stage_gate_and_404(make_app):
    app, _ctx, pid, _ids = _setup(make_app, stage="outline_pending")
    client = TestClient(app)
    r = client.get(f"/api/projects/{pid}/document")
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_stage_invalid"
    assert client.get("/api/projects/nope/document").status_code == 404


def test_document_writing_stage_all_confirmed_ok(make_app):
    app, _ctx, pid, _ids = _setup(make_app, stage="writing")
    r = TestClient(app).get(f"/api/projects/{pid}/document")
    assert r.status_code == 200