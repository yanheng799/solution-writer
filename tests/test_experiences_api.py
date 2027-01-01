"""切片 6 API 测试（docs/m2-design.md §6.3 experiences 只读端点 / §11.7 confirm
触发提炼 / §10.3 大纲确认触发模板锚点；裁决 1/2/8/10）。"""
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _distill_json(content="表格须显式标注单位", category="preference"):
    return _resp(json.dumps({"experiences": [{"category": category, "content": content}]},
                            ensure_ascii=False))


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


# ── 只读端点 ──────────────────────────────────────────


def test_project_experiences_list_shape_and_404(make_app):
    app, ctx, pid, _ids = _setup(make_app)
    ExperiencesRepo(ctx.db).insert(scope="project", category="preference",
                                   content="表格须标注单位", source="edit",
                                   project_id=pid)
    client = TestClient(app)
    items = client.get(f"/api/projects/{pid}/experiences").json()["items"]
    assert items[0]["content"] == "表格须标注单位"
    assert set(items[0]) == {"id", "scope", "category", "content", "source",
                             "source_chapter_id", "adopt_count", "updated_at"}
    assert client.get("/api/projects/nope/experiences").status_code == 404


def test_global_experiences_filters_and_validation(make_app):
    app, ctx, _pid, _ids = _setup(make_app)
    repo = ExperiencesRepo(ctx.db)
    repo.insert(scope="global", category="review", content="评审共性甲", source="review")
    repo.insert(scope="global", category="preference", content="偏好乙", source="template")
    client = TestClient(app)
    items = client.get("/api/experiences").json()["items"]
    assert len(items) == 2
    items = client.get("/api/experiences", params={"category": "review"}).json()["items"]
    assert [i["content"] for i in items] == ["评审共性甲"]
    items = client.get("/api/experiences", params={"limit": 1}).json()["items"]
    assert len(items) == 1
    r = client.get("/api/experiences", params={"scope": "project"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert client.get("/api/experiences", params={"limit": 0}).status_code == 422


# ── confirm 触发提炼（裁决 2）─────────────────────────


def test_confirm_edited_triggers_edit_distill(make_app):
    fake = FakeModel(script=[_resp("结论：新摘要"), _distill_json()])
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], content_md="旧正文", status="awaiting_confirm")
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                             json={"content_md": "新正文"})
    assert r.status_code == 200
    body = r.json()
    assert body["experience_run_id"] is not None
    run = RunsRepo(ctx.db).get(body["experience_run_id"])
    assert run["kind"] == "experience" and run["status"] == "succeeded"
    assert json.loads(run["meta_json"])["created"] == 1
    rows = ExperiencesRepo(ctx.db).list_by_project(pid)
    assert rows[0]["source"] == "edit" and rows[0]["source_chapter_id"] == ids[0]
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert ("experience.distilled", {"run_id": run["id"], "created": 1, "merged": 0,
                                     "scope": "project"}) in events


def test_confirm_review_issues_triggers_review_distill(make_app):
    fake = FakeModel(script=[_distill_json("评审须核对数值", "review")])
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], content_md="正文", status="awaiting_confirm",
                                review_issues_json='[{"severity":"high","type":"param",'
                                                     '"suggestion":"改 120"}]')
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 200 and r.json()["experience_run_id"] is not None
    rows = ExperiencesRepo(ctx.db).list_by_project(pid)
    assert rows[0]["source"] == "review" and rows[0]["category"] == "review"


def test_confirm_no_action_no_distill(make_app):
    app, ctx, pid, ids = _setup(make_app)
    ChaptersRepo(ctx.db).update(ids[0], content_md="正文", status="awaiting_confirm")
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 200 and r.json()["experience_run_id"] is None
    assert RunsRepo(ctx.db).latest_succeeded_meta(pid, "experience") is None


def test_confirm_no_key_skips_distill(make_app):
    fake = FakeModel(script=[_resp("结论：摘要")])
    app, ctx, pid, ids = _setup(make_app, fake, dashscope_api_key="")
    ChaptersRepo(ctx.db).update(ids[0], content_md="旧", status="awaiting_confirm")
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                             json={"content_md": "新"})
    assert r.status_code == 200 and r.json()["experience_run_id"] is None


def test_experience_run_does_not_block_next_chapter(make_app):
    # 裁决 1：提炼轻任务在途 → 下一章 generate/confirm 不受阻
    fake = FakeModel(script=[_resp("# 章2\n正文"), _resp('{"issues":[]}'),
                             _resp("结论：章2摘要")])
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], status="confirmed")
    RunsRepo(ctx.db).create(pid, "experience")           # 模拟提炼在途
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[1]}/generate")
    assert r.status_code == 202
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[1]}/confirm")
    assert r.status_code == 200


# ── 大纲确认触发模板锚点（裁决 8）─────────────────────


def _template(ctx, pid, tmp_path):
    dest = tmp_path / "tpl.md"
    dest.write_text("# 模板\n风格正文", encoding="utf-8")
    FileRepo(ctx.db).create(file_id="tpl", project_id=pid, category="template",
                            original_filename="tpl.docx", stored_path=str(dest),
                            file_size=1, mime_type="application/msword")
    FileRepo(ctx.db).update("tpl", parse_status="completed", markdown_path=str(dest))


def test_outline_confirm_triggers_template_anchors_once(make_app, tmp_path):
    fake = FakeModel(script=[_distill_json("模板风格须简洁")])
    app, ctx, pid, _ids = _setup(make_app, fake, stage="outline_pending", n=0)
    _template(ctx, pid, tmp_path)
    OutlinesRepo(ctx.db).upsert(pid, "# 章1\n要点", "draft", 1)
    client = TestClient(app)
    r = client.post(f"/api/projects/{pid}/outline/confirm")
    assert r.status_code == 200
    rows = ExperiencesRepo(ctx.db).list_by_project(pid)
    assert len(rows) == 1 and rows[0]["source"] == "template"
    assert rows[0]["scope"] == "project"
    # 再确认（追加章）→ 不再提炼锚点
    OutlinesRepo(ctx.db).upsert(pid, "# 章1\n要点\n# 章2\n要点二", "draft", 2)
    r = client.post(f"/api/projects/{pid}/outline/confirm")
    assert r.status_code == 200
    assert len(ExperiencesRepo(ctx.db).list_by_project(pid)) == 1
    assert len(fake.calls) == 1


def test_outline_confirm_survives_bad_template_encoding(make_app, tmp_path):
    """模板 md 非 UTF-8：确认仍 200，且 outline.confirmed 事件照常发出。"""
    app, ctx, pid, _ids = _setup(make_app, FakeModel(script=[]),
                                 stage="outline_pending", n=0)
    dest = tmp_path / "bad.md"
    dest.write_bytes(b"\xff\xfe\x00bad")
    FileRepo(ctx.db).create(file_id="tpl", project_id=pid, category="template",
                            original_filename="bad.docx", stored_path=str(dest),
                            file_size=5, mime_type="application/msword")
    FileRepo(ctx.db).update("tpl", parse_status="completed", markdown_path=str(dest))
    OutlinesRepo(ctx.db).upsert(pid, "# 章1\n要点", "draft", 1)
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/outline/confirm")
    assert r.status_code == 200
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert any(e == "outline.confirmed" for e, _ in events)


def test_confirm_survives_distill_trigger_failure(make_app, monkeypatch):
    """提炼触发建 run 失败：确认仍 200（experience_run_id 为 null），事件不丢。"""
    fake = FakeModel(script=[_resp("结论：新摘要")])
    app, ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], content_md="旧正文", status="awaiting_confirm")

    def boom(self, *args, **kwargs):
        raise RuntimeError("建 run 失败")

    monkeypatch.setattr(RunsRepo, "create", boom)
    q = subscribe(ctx, pid)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                             json={"content_md": "新正文"})
    assert r.status_code == 200 and r.json()["experience_run_id"] is None
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert any(e == "chapter.confirmed" for e, _ in events)