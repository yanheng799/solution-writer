"""编排埋点集成测试（issue #8 验收 1/2；docs/m1-design.md §6.2 payload 逐字）。"""
import asyncio
import json

from solution_writer.parser.mineru import ParseValidationError
from solution_writer.services.ingest import parse_file
from tests.fakes import FakeProvider, make_parsed_zip
from tests.test_sse_endpoint import _add_file, _collect

MD = "# 标题\n\n核心交换机选用 S12700E 系列，配置双引擎冗余，内容充分成块便于检索。\n\n" \
     "| a | b |\n|---|---|\n| 1 | 2 |\n\n![图](images/a.jpg)\n"

INSERT_PROJECT = ("INSERT INTO projects (id, name, created_at, updated_at)"
                  " VALUES ('p-fix', 'P', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')")


def _setup(make_app, fake, **kw):
    kw.setdefault("mineru_api_token", "tok")
    kw.setdefault("poll_base_interval", 0.01)
    return make_app(provider_factory=lambda: fake, **kw)


async def _drive(app, pid, fid, stop_after):
    """先建立订阅，再驱动解析（generator 直驱，单事件循环并发）。"""
    from tests.test_sse_endpoint import _collect
    consume = asyncio.create_task(_collect(app.state.ctx, pid, stop_after=stop_after))
    await asyncio.sleep(0.02)                    # 订阅建立 + connected 帧
    await parse_file(app.state.ctx, fid)
    await asyncio.wait_for(consume, timeout=5)
    return consume.result()


def test_full_sequence_connected_status_progress_completed(make_app):
    # 验收 1：FakeProvider 解析期间收到 connected → status → progress → completed
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md=MD, middle=True, images=(("images/a.jpg", b"jpg"),)))
    app = _setup(make_app, fake)

    async def scenario():
        app.state.ctx.db.conn().execute(INSERT_PROJECT)
        fid = _add_file(app, "p-fix", "f1")
        return await _drive(app, "p-fix", fid, stop_after=6)

    frames = asyncio.run(scenario())
    kinds = [f[0] for f in frames]
    assert kinds == ["connected",
                     "file.parse.status", "file.parse.status", "file.parse.status",
                     "file.parse.progress", "file.parse.completed"], kinds
    st1 = frames[1][1]
    assert st1 == {"file_id": "f1", "parse_status": "uploaded",
                   "original_filename": "a.pdf"}
    assert frames[2][1]["parse_status"] == "submitted"
    assert frames[3][1]["parse_status"] == "parsing"
    prog = frames[4][1]
    assert prog == {"file_id": "f1", "extracted_pages": 3, "total_pages": 10}
    comp = frames[5][1]
    assert comp["file_id"] == "f1"
    assert comp["chunk_count"] >= 1 and comp["image_count"] >= 1
    assert comp["degraded"] is False
    ids = [f[2] for f in frames]
    assert ids == list(range(len(frames)))                       # id 连接内单调递增


def test_failed_event_with_retryable(make_app):
    # 验收 2：失败路径推 file.parse.failed，payload 含错误码与 retryable
    fake = FakeProvider(submit_error=ParseValidationError("full.md 可见字符不足"))
    app = _setup(make_app, fake)

    async def scenario():
        app.state.ctx.db.conn().execute(INSERT_PROJECT)
        fid = _add_file(app, "p-fix", "f1")
        return await _drive(app, "p-fix", fid, stop_after=2)

    frames = asyncio.run(scenario())
    kinds = [f[0] for f in frames]
    assert kinds == ["connected", "file.parse.failed"], kinds
    payload = frames[1][1]
    assert payload["file_id"] == "f1"
    # M1-6：§10.4 场景③——R1/R2 校验失败归 incomplete（原 internal_error 分类升级）
    assert payload["parse_error_code"] == "incomplete"
    assert payload["parse_error_message"]
    assert payload["retryable"] is True


def test_failed_payload_single_line_json(make_app):
    # 审查重点 3：error_message 含换行/引号 → data 仍是单行合法 JSON，解析不中断
    fake = FakeProvider(submit_error=RuntimeError('带"引号"和\n换行的\n错误消息'))
    app = _setup(make_app, fake)

    async def scenario():
        app.state.ctx.db.conn().execute(INSERT_PROJECT)
        fid = _add_file(app, "p-fix", "f1")
        return await _drive(app, "p-fix", fid, stop_after=2)

    frames = asyncio.run(scenario())
    payload = frames[1][1]
    assert "\n" in payload["parse_error_message"]                # 值完整传输
    assert json.dumps(payload).count("\n") == 0                  # 序列化后单行


def test_token_missing_fails_event(make_app):
    # §10.1：token 缺失也发 failed 事件（解析编排启动时发现 → 推 SSE 失败事件）
    fake = FakeProvider()
    app = _setup(make_app, fake, mineru_api_token="")

    async def scenario():
        app.state.ctx.db.conn().execute(INSERT_PROJECT)
        fid = _add_file(app, "p-fix", "f1")
        return await _drive(app, "p-fix", fid, stop_after=2)

    frames = asyncio.run(scenario())
    assert frames[1][0] == "file.parse.failed"
    assert frames[1][1]["parse_error_code"] == "parse_unavailable"
    assert frames[1][1]["retryable"] is True
    assert fake.submit_calls == []
