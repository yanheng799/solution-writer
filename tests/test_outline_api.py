"""大纲生成/GET/PUT 端点测试（docs/m2-design.md §10.2/§5.4/§6.3/§7）。"""
import time

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from tests.fakes_model import FakeModel

OUTLINE_MD = ("# 1 项目概述\n建设背景与目标。\n\n"
              "# 2 网络架构\n核心交换与带宽设计。\n\n"
              "# 3 实施计划\n工期安排。\n")

T = "2027-01-01T00:00:00Z"


def _seed(make_app, fake_model, stage="outline_pending"):
    """项目（指定 stage）+ confirmed 参数 + completed 模板文件（真 md 落盘）。"""
    app = make_app(model_factory=lambda purpose: fake_model,
                   dashscope_api_key="ds", mineru_api_token="tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("特高压组塔方案")["id"]
    if stage != "materials":
        ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ParamsRepo(ctx.db).bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])
    ParamsRepo(ctx.db).update_item(ids[0], status="confirmed")
    # completed 模板文件（markdown_path 真落盘）
    fid = FileRepo(ctx.db).create(
        file_id="f-tpl", project_id=pid, category="template",
        original_filename="模板.docx", stored_path="x/模板.docx",
        file_size=1, mime_type="application/pdf")["id"]
    md_path = ctx.settings.data_dir / "projects" / pid / "files" / fid / "parsed" / "full.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("# 模板章\n\n## 模板节\n正文\n", encoding="utf-8")
    FileRepo(ctx.db).update(fid, parse_status="completed", markdown_path=str(md_path))
    return app, TestClient(app), pid


def _wait_run(ctx, run_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = RunsRepo(ctx.db).get(run_id)
        if run["status"] != "running":
            return run
        time.sleep(0.01)
    raise AssertionError("run 超时未到终态")


def _resp_model(md: str) -> ChatResponse:
    return ChatResponse(content=[TextBlock(type="text", text=md)], is_last=True)


def test_generate_happy_path(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    from solution_writer.events import subscribe
    q = subscribe(ctx, pid)

    resp = client.post(f"/api/projects/{pid}/outline/generate")
    assert resp.status_code == 202
    body = resp.json()
    assert body["kind"] == "outline" and body["status"] == "running"
    run = _wait_run(ctx, body["run_id"])
    assert run["status"] == "succeeded", run["error_message"]

    outline = client.get(f"/api/projects/{pid}/outline").json()
    # 编排对模型输出做 strip 落库（尾部空白清理；GET→PUT 往返一致）
    assert outline["content_md"] == OUTLINE_MD.strip()
    assert outline["status"] == "draft" and outline["version"] == 1

    # §10.2 上下文：system+user 含项目名/模板骨架/参数摘要
    all_text = " ".join(str(m) for m in fake_model.calls[0]["messages"])
    assert "特高压组塔方案" in all_text
    assert "模板章" in all_text                    # 模板骨架
    assert "工期: 90 天" in all_text               # 已确认参数摘要

    events = []
    while not q.empty():
        events.append(q.get_nowait())
    kinds = [e[0] for e in events]
    assert "outline.started" in kinds and "outline.completed" in kinds
    completed = next(p for e, p in events if e == "outline.completed")
    assert completed["version"] == 1 and completed["chapter_count"] == 3


def test_generate_again_increments_version(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    r1 = client.post(f"/api/projects/{pid}/outline/generate").json()
    _wait_run(ctx, r1["run_id"])
    fake_model._queue = [_resp_model(OUTLINE_MD + "\n# 4 新章\n要点。\n")]
    fake_model._last = fake_model._queue[0]
    r2 = client.post(f"/api/projects/{pid}/outline/generate").json()
    run2 = _wait_run(ctx, r2["run_id"])
    assert run2["status"] == "succeeded"
    outline = client.get(f"/api/projects/{pid}/outline").json()
    assert outline["version"] == 2                 # §5.4 生成 +1


def test_generate_model_error_run_failed(make_app):
    # 模型输出无标题 → run failed(model_error)、outlines 不写、SSE failed、stage 不变
    fake_model = FakeModel(script=[_resp_model("这不是大纲，没有任何标题行。")])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    from solution_writer.events import subscribe
    q = subscribe(ctx, pid)
    r = client.post(f"/api/projects/{pid}/outline/generate").json()
    run = _wait_run(ctx, r["run_id"])
    assert run["status"] == "failed" and run["error_code"] == "model_error"
    assert client.get(f"/api/projects/{pid}/outline").status_code == 404
    assert ProjectRepo(ctx.db).get_stage(pid) == "outline_pending"
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert "outline.failed" in [e[0] for e in events]


def test_generate_busy_409(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    app, client, pid = _seed(make_app, fake_model)
    RunsRepo(app.state.ctx.db).create(pid, "outline")     # 人造在途
    resp = client.post(f"/api/projects/{pid}/outline/generate")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "outline_busy"


def test_generate_wrong_stage_409(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    _app, client, pid = _seed(make_app, fake_model, stage="materials")
    resp = client.post(f"/api/projects/{pid}/outline/generate")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "project_stage_invalid"


def test_generate_no_key_503(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    app = make_app(model_factory=lambda purpose: fake_model,
                   dashscope_api_key="", mineru_api_token="tok")
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    ProjectRepo(app.state.ctx.db).set_stage(pid, "outline_pending")
    resp = TestClient(app).post(f"/api/projects/{pid}/outline/generate")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "model_unavailable"


def test_get_outline_404(make_app):
    fake_model = FakeModel(script=[])
    _app, client, pid = _seed(make_app, fake_model)
    resp = client.get(f"/api/projects/{pid}/outline")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "outline_not_found"


def test_put_outline_back_to_draft_no_version_bump(make_app):
    fake_model = FakeModel(script=[_resp_model(OUTLINE_MD)])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    r1 = client.post(f"/api/projects/{pid}/outline/generate").json()
    _wait_run(ctx, r1["run_id"])                       # draft v1
    edited = OUTLINE_MD + "\n# 4 用户新增章\n用户要点。\n"
    resp = client.put(f"/api/projects/{pid}/outline", json={"content_md": edited})
    assert resp.status_code == 200
    body = resp.json()
    assert body["content_md"] == edited
    assert body["status"] == "draft" and body["version"] == 1   # §5.4 PUT 不增 version


def test_put_outline_empty_422(make_app):
    fake_model = FakeModel(script=[])
    _app, client, pid = _seed(make_app, fake_model)
    resp = client.put(f"/api/projects/{pid}/outline", json={"content_md": "   "})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "outline_empty"


def test_put_outline_gate(make_app):
    fake_model = FakeModel(script=[])
    _app, client, pid = _seed(make_app, fake_model, stage="materials")
    resp = client.put(f"/api/projects/{pid}/outline", json={"content_md": "# x"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "project_stage_invalid"
