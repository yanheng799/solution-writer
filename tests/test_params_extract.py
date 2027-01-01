"""参数抽取编排集成测试（docs/m2-design.md §9/§13.1；审查重点 1/4/5）。"""
import json

from agentscope.message import TextBlock, ToolCallBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.repositories.projects import ProjectRepo
from tests.fakes import FakeProvider, make_parsed_zip
from tests.fakes_model import FakeModel
from tests.test_sse_endpoint import _add_file

MD = ("# 2.1 网络架构\n\n"
      "核心交换机选用 S12700E 系列。工期为 90 天，预算 500 万元。\n")


def _seed(make_app, fake_model):
    fake_provider = FakeProvider(zip_bytes=make_parsed_zip(md=MD))
    app = make_app(provider_factory=lambda: fake_provider,
                   model_factory=lambda purpose: fake_model,
                   mineru_api_token="tok", dashscope_api_key="ds-tok",
                   poll_base_interval=0.01)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    # 直接入库切块（带 char 区间，供 locate/search 命中与 citation 白名单）
    from solution_writer.repositories.chunks import ChunkRepo
    ChunkRepo(ctx.db).bulk_insert(pid, fid, [
        {"chunk_index": 0, "heading_path": "2.1 网络架构", "text": MD.strip(),
         "page_numbers": "3", "char_start": 0, "char_end": len(MD)}])
    client = TestClient(app)
    return app, client, pid


def _whitelist_json(tool_citation: str) -> str:
    return json.dumps({"params": [
        {"kind": "item", "name": "工期", "value": "90", "unit": "天",
         "citations": [tool_citation]},
        {"kind": "item", "name": "预算", "value": "500 万元", "unit": "",
         "citations": ["[来源: 幻觉文件.pdf > 不存在 > #99]"]},   # 白名单外
    ]}, ensure_ascii=False)


def test_extract_happy_path_whitelist_and_stage(make_app):
    from solution_writer.repositories.runs import RunsRepo
    from solution_writer.services.retrieval_tools import wrap_search_ranked

    # 先造脚本：需要先知道工具真实 citation 串——用 wrap 直查一次
    probe_app = make_app(provider_factory=lambda: FakeProvider(),
                         model_factory=lambda purpose: FakeModel(script=[]))
    probe_ctx = probe_app.state.ctx
    probe_pid = ProjectRepo(probe_ctx.db).create("probe")["id"]
    probe_fid = _add_file(probe_app, probe_pid, fid="probe-f1")
    from solution_writer.repositories.chunks import ChunkRepo
    ChunkRepo(probe_ctx.db).bulk_insert(probe_pid, probe_fid, [
        {"chunk_index": 0, "heading_path": "2.1 网络架构", "text": MD.strip(),
         "page_numbers": "3", "char_start": 0, "char_end": len(MD)}])
    wl_probe: dict[str, dict] = {}
    wrap_search_ranked(probe_ctx, probe_pid, whitelist=wl_probe)("工期", top_k=3)
    tool_citation = next(iter(wl_probe))

    fake_model = FakeModel(script=[])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    fake_model._queue = [
        ChatResponse(content=[ToolCallBlock(id="t1", type="tool_call",
                                            name="search_ranked",
                                            input=json.dumps({"query": "工期",
                                                              "top_k": 3}))],
                     is_last=False),
        ChatResponse(content=[TextBlock(type="text",
                                        text=_whitelist_json(tool_citation))],
                     is_last=True),
    ]

    from solution_writer.events import subscribe
    frames_q = subscribe(ctx, pid)
    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/extract")
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    # TestClient 等 background 完成——run 已终态
    run = RunsRepo(ctx.db).get(run_id)
    assert run["status"] == "succeeded", run
    items = client.get(f"/api/projects/{pid}/params").json()
    body = items["items"]
    assert len(body) == 2
    by_name = {r["canonical_name"]: r for r in body}
    # 白名单内引用保留（I5：结构化 citations，含 citation 展示串与溯源字段）
    cites = by_name["工期"]["citations"]
    assert cites and cites[0]["citation"] == tool_citation
    assert cites[0]["heading_path"] and "source_file_id" in cites[0]
    # 白名单外引用丢弃 + note 标记（审查重点 1）
    assert by_name["预算"]["citations"] == []
    assert "citation_unverified" in by_name["预算"]["note"]
    # stage 迁移（§5.1）
    assert ctx.db.conn().execute(
        "SELECT stage FROM projects WHERE id=?", (pid,)).fetchone()[0] == "params_pending"
    # SSE 事件（订阅在 parse 之前已建立——extract 由 background 执行）
    events = []
    while not frames_q.empty():
        events.append(frames_q.get_nowait())
    kinds = [e[0] for e in events]
    assert "params.extract.started" in kinds
    assert "params.extract.completed" in kinds
    assert "project.stage" in kinds


def test_extract_model_error_keeps_stage(make_app):
    # 审查重点 5：JSON 解析失败 → run failed(model_error, retryable)、stage 保持 materials
    fake_model = FakeModel(script=[])
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx
    fake_model._queue = [
        ChatResponse(content=[TextBlock(type="text", text="这不是 JSON 输出")],
                     is_last=True),
    ]
    from solution_writer.events import subscribe
    frames_q = subscribe(ctx, pid)
    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/extract")
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    run = __import__("solution_writer.repositories.runs", fromlist=["RunsRepo"]).RunsRepo(ctx.db).get(run_id)
    assert run["status"] == "failed" and run["error_code"] == "model_error"
    stage = ctx.db.conn().execute(
        "SELECT stage FROM projects WHERE id=?", (pid,)).fetchone()[0]
    assert stage == "materials"                              # 失败不迁移（审查重点 5）
    events = []
    while not frames_q.empty():
        events.append(frames_q.get_nowait())
    kinds = [e[0] for e in events]
    assert "params.extract.failed" in kinds


def test_extract_busy_409(make_app):
    # 审查重点 4：在途 run → 409 params_busy 不新建 run
    fake_model = FakeModel(script=[])
    app, client, pid = _seed(make_app, fake_model)
    from solution_writer.repositories.runs import RunsRepo
    RunsRepo(app.state.ctx.db).create(pid, "params_extract")   # 人造在途
    resp = client.post(f"/api/projects/{pid}/params/extract")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "params_busy"


def test_reextract_replaces_candidates_no_unique_crash(make_app):
    # 审查修复 C2：同项目连续 extract 两次——第二次先删 candidate、
    # 与既有 (name,unit,value) 去重，不撞 UNIQUE、不留半写入脏数据
    from solution_writer.repositories.runs import RunsRepo

    def build_script(tc):
        return [
            ChatResponse(content=[ToolCallBlock(id="t1", type="tool_call",
                                                name="search_ranked",
                                                input=json.dumps({"query": "工期"}))],
                         is_last=False),
            ChatResponse(content=[TextBlock(type="text", text=json.dumps(
                {"params": [{"kind": "item", "name": "工期", "value": "90",
                             "unit": "天", "citations": [tc]}]},
                ensure_ascii=False))], is_last=True),
        ]

    probe_app = make_app(model_factory=lambda purpose: FakeModel(script=[]))
    pctx = probe_app.state.ctx
    ppid = ProjectRepo(pctx.db).create("probe")["id"]
    pfid = _add_file(probe_app, ppid, fid="pf-re")
    from solution_writer.repositories.chunks import ChunkRepo
    ChunkRepo(pctx.db).bulk_insert(ppid, pfid, [
        {"chunk_index": 0, "heading_path": "2.1", "text": MD.strip(),
         "page_numbers": "", "char_start": 0, "char_end": len(MD)}])
    from solution_writer.services.retrieval_tools import wrap_search_ranked
    wl: dict = {}
    wrap_search_ranked(pctx, ppid, whitelist=wl)("工期", top_k=3)
    tc = next(iter(wl))

    fake_model = FakeModel(script=build_script(tc))
    app, client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx

    r1 = client.post(f"/api/projects/{pid}/params/extract")
    run1 = RunsRepo(ctx.db).get(r1.json()["run_id"])
    assert run1["status"] == "succeeded"
    assert ctx.db.conn().execute(
        "SELECT COUNT(*) FROM param_items WHERE project_id=?", (pid,)).fetchone()[0] == 1

    # 第二次抽取（stage=params_pending 允许）：candidate 先删后插、同元组去重
    fake_model._queue = build_script(tc)
    fake_model._last = build_script(tc)[-1]
    r2 = client.post(f"/api/projects/{pid}/params/extract")
    assert r2.status_code == 202
    run2 = RunsRepo(ctx.db).get(r2.json()["run_id"])
    assert run2["status"] == "succeeded", run2["error_message"]
    assert ctx.db.conn().execute(
        "SELECT COUNT(*) FROM param_items WHERE project_id=?", (pid,)).fetchone()[0] == 1

    # 用户确认后再抽取：confirmed 行保留，同元组候选跳过（不撞 UNIQUE）
    item = client.get(f"/api/projects/{pid}/params").json()["items"][0]
    client.patch(f"/api/projects/{pid}/params/{item['id']}", json={"status": "confirmed"})
    fake_model._queue = build_script(tc)
    fake_model._last = build_script(tc)[-1]
    r3 = client.post(f"/api/projects/{pid}/params/extract")
    run3 = RunsRepo(ctx.db).get(r3.json()["run_id"])
    assert run3["status"] == "succeeded", run3["error_message"]
    rows = ctx.db.conn().execute(
        "SELECT status FROM param_items WHERE project_id=?", (pid,)).fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "confirmed"   # 无新 candidate 重复行


def test_extract_waits_for_project_lock(make_app):
    # 审查修复 I9：抽取与解析共用项目锁（§5.5/D35）——锁被占时抽取等待
    import asyncio as _a

    from solution_writer.repositories.runs import RunsRepo
    from solution_writer.services.ingest import get_project_lock
    from solution_writer.services.params import run_params_extract

    fake_model = FakeModel(script=[
        ChatResponse(content=[TextBlock(type="text", text='{"params": []}')],
                     is_last=True)])
    app, _client, pid = _seed(make_app, fake_model)
    ctx = app.state.ctx

    async def scenario():
        lock = get_project_lock(ctx, pid)
        await lock.acquire()
        run = RunsRepo(ctx.db).create(pid, "params_extract")
        task = _a.create_task(run_params_extract(ctx, pid, run["id"]))
        await _a.sleep(0.2)
        assert not task.done()                       # 锁被占 → 抽取等待
        lock.release()
        await _a.wait_for(task, timeout=5)
        return RunsRepo(ctx.db).get(run["id"])["status"]

    assert _a.run(scenario()) == "succeeded"
