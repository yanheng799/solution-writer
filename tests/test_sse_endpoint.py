"""SSE 端点测试（docs/m1-design.md §6）。

主驱动：直接消费 `event_frames` async generator（与传输解耦——审查重构 #5），
喂事件、取帧、aclose 即同步触发 finally 清理。另保留一条手动 ASGI 端到端
测试验证真实 StreamingResponse 传输层。
"""
import asyncio
import json

import httpx
import pytest

from solution_writer.api.sse import event_frames
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo


@pytest.fixture()
def fx_app(make_app):
    return make_app(heartbeat_seconds=0.05)


def _add_file(app, pid, fid="f1", status="pending"):
    dest = (app.state.ctx.settings.data_dir / "projects" / pid / "files" / fid / "a.pdf")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"%PDF")
    FileRepo(app.state.ctx.db).create(file_id=fid, project_id=pid,
                                      category="project_material", original_filename="a.pdf",
                                      stored_path=str(dest), file_size=4,
                                      mime_type="application/pdf")
    if status != "pending":
        FileRepo(app.state.ctx.db).update(fid, parse_status=status)
    return fid


def _parse_frame(raw: str) -> tuple:
    event = data = fid = None
    for line in raw.split("\n"):
        if line.startswith("id:"):
            fid = int(line[3:].strip())
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = json.loads(line[5:].strip())
    return event, data, fid


async def _collect(ctx, pid, *, feed=None, stop_after=None, max_frames=50):
    """驱动 event_frames：feed(ctx) 协程在订阅建立后发布事件；
    stop_after 满即 aclose（同步触发 finally 清理）。"""
    frames = []
    gen = event_frames(ctx, pid, ctx.db)

    async def pump():
        async for raw in gen:
            frames.append(_parse_frame(raw))
            if (stop_after is not None and len(frames) >= stop_after) \
                    or len(frames) >= max_frames:
                await gen.aclose()
                return

    task = asyncio.create_task(pump())
    await asyncio.sleep(0.02)                    # 订阅建立 + connected 帧
    if feed is not None:
        await feed(ctx)
    await asyncio.wait_for(task, timeout=5)
    return frames


def test_connected_snapshot_and_ids(fx_app):
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        _add_file(fx_app, pid, "f1", status="parsing")
        _add_file(fx_app, pid, "f2", status="completed")   # 终态不进快照
        frames = await _collect(fx_app.state.ctx, pid, stop_after=1)
        assert frames[0] == ("connected",
                             {"snapshot": [{"file_id": "f1", "parse_status": "parsing"}],
                              "project": {"stage": "materials", "running": None,
                                          "counts": {"chapters_total": 0,
                                                     "chapters_confirmed": 0}}}, 0)
    asyncio.run(scenario())


def test_events_and_heartbeat_flow(fx_app):
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        seen = []

        async def feed(ctx):
            from solution_writer.events import publish
            for i in range(3):
                await asyncio.sleep(0.06)            # 穿插心跳（0.05s 间隔）
                publish(ctx, pid, "file.parse.status",
                        {"file_id": "f1", "parse_status": "uploaded", "seq": i})

        frames = await _collect(fx_app.state.ctx, pid, feed=feed, max_frames=8)
        kinds = [f[0] for f in frames]
        assert kinds[0] == "connected" and "heartbeat" in kinds
        assert kinds.count("file.parse.status") == 3
        ids = [f[2] for f in frames]
        assert ids == list(range(len(frames)))       # id 连接内单调递增
        _ = seen
    asyncio.run(scenario())


def test_project_removal_closes_stream(fx_app):
    # 心跳分支发现项目不存在（删除场景）→ 服务端关流（generator 正常结束）
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        ProjectRepo(fx_app.state.ctx.db).delete(pid)   # 先删：首个心跳即关流
        frames = await _collect(fx_app.state.ctx, pid, max_frames=5)
        assert frames[0][0] == "connected"
        assert len(frames) <= 2                        # connected + ≤1 心跳后关流
    asyncio.run(scenario())


def test_queue_cleaned_after_stream_close(fx_app):
    # 审查重点 2：generator aclose 同步触发 finally 清理（无死队列）
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        await _collect(fx_app.state.ctx, pid, stop_after=1)
        assert fx_app.state.ctx.event_buses.get(pid) in (None, {})
    asyncio.run(scenario())


def test_subscribe_race_snapshot_still_consistent(fx_app):
    # 审查重点 5：订阅后再查快照——快照与订阅之间无窗口丢失
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        _add_file(fx_app, pid, "f1", status="pending")
        frames = await _collect(fx_app.state.ctx, pid, stop_after=1)
        assert frames[0][1]["snapshot"] == [{"file_id": "f1", "parse_status": "pending"}]
    asyncio.run(scenario())


def test_unknown_project_404(fx_app):
    async def scenario():
        transport = httpx.ASGITransport(app=fx_app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            resp = await ac.get("/api/projects/missing/events")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "project_not_found"
    asyncio.run(scenario())


def test_streaming_transport_end_to_end(fx_app):
    # 传输层端到端（唯一保留的手动 ASGI）：真实 StreamingResponse 输出 connected 帧
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "GET", "scheme": "http",
            "path": f"/api/projects/{pid}/events",
            "raw_path": f"/api/projects/{pid}/events".encode(), "query_string": b"",
            "root_path": "", "headers": [(b"host", b"t")],
            "client": ("t", 0), "server": ("t", 80),
        }
        got: list[str] = []

        async def receive():
            await asyncio.Event().wait()

        async def send(msg):
            if msg["type"] == "http.response.body":
                got.append(msg.get("body", b"").decode("utf-8"))
                if len(got) >= 1:
                    raise _ClientDisconnect()

        class _ClientDisconnect(Exception):
            pass

        try:
            await asyncio.wait_for(fx_app(scope, receive, send), timeout=5)
        except _ClientDisconnect:
            pass
        assert any("event: connected" in chunk for chunk in got)
    asyncio.run(scenario())


def test_connected_project_payload_with_running_chapter(fx_app):
    # M2-5（§7）：connected.project 含 stage/在途 run/章节计数
    from solution_writer.repositories.chapters import ChaptersRepo
    from solution_writer.repositories.runs import RunsRepo

    async def scenario():
        ctx = fx_app.state.ctx
        pid = ProjectRepo(ctx.db).create("P")["id"]
        ProjectRepo(ctx.db).set_stage(pid, "writing")
        ids = ChaptersRepo(ctx.db).bulk_create(pid, [
            {"order_index": 1, "title": "章1", "level": 1},
            {"order_index": 2, "title": "章2", "level": 1}])
        ChaptersRepo(ctx.db).update(ids[0], status="confirmed")
        run = RunsRepo(ctx.db).create(pid, "chapter", chapter_id=ids[1])
        frames = await _collect(ctx, pid, stop_after=1)
        assert frames[0][1]["project"] == {
            "stage": "writing",
            "running": {"run_id": run["id"], "kind": "chapter",
                        "chapter_id": ids[1]},
            "counts": {"chapters_total": 2, "chapters_confirmed": 1}}
    asyncio.run(scenario())
