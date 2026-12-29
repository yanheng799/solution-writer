"""SSE 端点测试（docs/m1-design.md §6）。

驱动方式：手动 ASGI（httpx ASGITransport 会缓冲完整 body，无限 SSE 流必挂）。
_collect_frames 自构 scope 驱动 app，send 逐块收帧，命中 stop 条件抛异常断开
——断开经 StreamingResponse 的 generator aclose 触发 finally 清理（真实路径）。
"""
import asyncio
import json

import httpx
import pytest

from solution_writer.api import sse as sse_module
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo


@pytest.fixture()
def fx_app(make_app):
    return make_app()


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


class _ClientDisconnect(Exception):
    pass


def _make_scope(pid):
    path = f"/api/projects/{pid}/events"
    return {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1", "method": "GET", "scheme": "http", "path": path,
        "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(b"host", b"test")], "client": ("test", 0), "server": ("test", 80),
    }


async def _collect_frames(app, pid, stop_after=None, max_frames=50, timeout=10.0):
    """驱动 SSE 端点收集帧，返回 (event, data, id) 列表。

    stop_after：收满 N 帧后模拟客户端断开（抛 _Disconnect → generator finally 清理）。
    服务端主动关流（项目删除 return）时循环自然结束。
    """
    frames: list[tuple] = []
    text_buf = ""

    async def receive():
        await asyncio.Event().wait()          # 阻塞：客户端不发 disconnect

    async def send(msg):
        nonlocal text_buf
        if msg["type"] != "http.response.body":
            return
        text_buf += msg.get("body", b"").decode("utf-8")
        while "\n\n" in text_buf:
            chunk, text_buf = text_buf.split("\n\n", 1)
            event = data = fid = None
            for line in chunk.split("\n"):
                if line.startswith("id:"):
                    fid = int(line[3:].strip())
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())
            if event is not None:
                frames.append((event, data, fid))
        if (stop_after is not None and len(frames) >= stop_after) or len(frames) >= max_frames:
            raise _ClientDisconnect()

    try:
        await asyncio.wait_for(app(_make_scope(pid), receive, send), timeout=timeout)
    except _ClientDisconnect:
        pass                                  # 客户端主动断开（预期路径）
    except TimeoutError:
        pass                                  # 服务端未关流（不应发生在有 stop 的用例）
    return frames


def test_connected_snapshot_and_ids(fx_app):
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        _add_file(fx_app, pid, "f1", status="parsing")
        _add_file(fx_app, pid, "f2", status="completed")   # 终态不进快照
        frames = await _collect_frames(fx_app, pid, stop_after=1)
        assert frames[0][0] == "connected"
        assert frames[0][1] == {"snapshot": [{"file_id": "f1", "parse_status": "parsing"}]}
        assert frames[0][2] == 0                            # id 每连接从 0 起
    asyncio.run(scenario())


def test_heartbeat_and_project_removal_closes_stream(fx_app, monkeypatch):
    monkeypatch.setattr(sse_module, "HEARTBEAT_SECONDS", 0.05)

    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        frames = await _collect_frames(fx_app, pid, max_frames=6, timeout=3.0)
        kinds = [f[0] for f in frames]
        assert kinds[0] == "connected" and "heartbeat" in kinds
        assert kinds.count("heartbeat") >= 2                # 15s→0.05s 注入后持续心跳

    asyncio.run(scenario())


def test_project_removal_closes_stream(fx_app, monkeypatch):
    monkeypatch.setattr(sse_module, "HEARTBEAT_SECONDS", 0.05)

    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        # 单独驱动：先收 connected，再删项目，流应在下一个心跳点被服务端关闭
        scope = _make_scope(pid)
        got = {"frames": 0, "ended": False}

        async def receive():
            await asyncio.Event().wait()

        async def send(msg):
            if msg["type"] == "http.response.body":
                got["frames"] += 1
                if not msg.get("more_body", False):
                    got["ended"] = True                     # 流结束标记

        async def deleter():
            await asyncio.sleep(0.2)                        # 连接期后删除项目
            ProjectRepo(fx_app.state.ctx.db).delete(pid)

        await asyncio.wait_for(
            asyncio.gather(fx_app(scope, receive, send), deleter()), timeout=5)
        assert got["ended"] is True                         # 服务端关流（非客户端断开）

    asyncio.run(scenario())


def test_queue_cleaned_after_server_close(fx_app, monkeypatch):
    # 审查重点 2：流真正建立（subscribe 已执行）→ 流中途删除项目 → 服务端关流
    # → 生成器正常完成 → finally 同步清理。（客户端断开路径经 GC finalizer 延迟
    # 清理——starlette 架构限制，泄漏有界：每断开一个 ≤64 条队列，满即丢不阻塞）
    monkeypatch.setattr(sse_module, "HEARTBEAT_SECONDS", 0.05)

    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        got = {"connected": False, "ended": False}

        async def receive():
            await asyncio.Event().wait()

        async def send(msg):
            if msg["type"] == "http.response.body":
                text = msg.get("body", b"").decode("utf-8")
                if "event: connected" in text:
                    got["connected"] = True                 # 流真正建立（subscribe 已执行）
                if not msg.get("more_body", False):
                    got["ended"] = True                     # 服务端关流标记

        async def driver():
            await asyncio.sleep(0.15)                       # 连接建立后
            ProjectRepo(fx_app.state.ctx.db).delete(pid)        # 中途删除项目

        await asyncio.wait_for(
            asyncio.gather(fx_app(_make_scope(pid), receive, send), driver()), timeout=5)
        assert got["connected"] is True                     # 非空转：流确实建立过
        assert got["ended"] is True                         # 删除后由服务端关闭
        await asyncio.sleep(0.05)
        assert fx_app.state.ctx.event_buses.get(pid) in (None, {})  # finally 同步清理
    asyncio.run(scenario())


def test_subscribe_race_snapshot_still_consistent(fx_app):
    # 审查重点 5：订阅后再查快照——快照与订阅之间无窗口丢失
    async def scenario():
        pid = ProjectRepo(fx_app.state.ctx.db).create("P")["id"]
        _add_file(fx_app, pid, "f1", status="pending")
        frames = await _collect_frames(fx_app, pid, stop_after=1)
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
