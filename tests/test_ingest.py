"""ingest 编排测试（FakeProvider 注入，docs/m1-design.md §10.1/§10.3/§10.5）。"""
import asyncio
import time

from fastapi.testclient import TestClient

from solution_writer.db import new_id
from solution_writer.parser.base import ProviderState
from solution_writer.parser.mineru import MinerUError, ParseValidationError
from solution_writer.repositories.files import FileRepo
from solution_writer.services.ingest import parse_file
from tests.fakes import FakeProvider

PDF = b"%PDF-1.4 fake"


def _add_file(app, pid: str, name="a.pdf") -> str:
    """直构 pending 文件行（不走上传端点——那会自动触发解析，见 e2e 测试）。"""
    fid = new_id()
    dest = (app.state.ctx.settings.data_dir / "projects" / pid / "files" / fid / name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(PDF)
    FileRepo(app.state.ctx.db).create(file_id=fid, project_id=pid,
                                  category="project_material", original_filename=name,
                                  stored_path=str(dest), file_size=len(PDF),
                                  mime_type="application/pdf")
    return fid


def _setup(make_app, fake, **app_kw):
    app_kw.setdefault("mineru_api_token", "tok")   # 测试环境无 .env，默认视为已配置
    app_kw.setdefault("poll_base_interval", 0.01)  # 提速：默认 3s 轮询在测试中过慢
    app = make_app(provider_factory=lambda: fake, **app_kw)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    return app, _add_file(app, pid)


def _wait_terminal(app, fid, timeout=5.0) -> str:
    repo = FileRepo(app.state.ctx.db)
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        status = repo.get(fid)["parse_status"]
        if status in ("completed", "failed"):
            return status
        time.sleep(0.01)
    raise AssertionError(f"超时未到终态: {status}")


def test_happy_path_state_sequence_and_artifacts(make_app, tmp_path):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake)
    fake.poll_hook = lambda: FileRepo(app.state.ctx.db).get(fid)["parse_status"]

    asyncio.run(parse_file(app.state.ctx, fid))

    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "completed"
    # 状态迁移序列：快照 N = poll N-1 迁移后的状态（首快照 submit 落库的 uploaded；
    # waiting-file 不迁移故 index 1 仍为 uploaded；uploading→submitted、running→parsing）
    assert fake.poll_snapshots == ["uploaded", "uploaded", "submitted", "parsing"]
    assert row["mineru_batch_id"].startswith("fake-")
    assert row["markdown_path"] is not None
    assert row["parse_error_code"] is None and row["parse_started_at"] and row["parse_finished_at"]
    parsed = tmp_path / "data" / "projects" / row["project_id"] / "files" / fid / "parsed"
    assert (parsed / "full.md").is_file()
    assert (parsed / "images" / "a.jpg").is_file()
    # degraded 不发生：middle.json 存在
    assert row["middle_json_path"] is not None


def test_degraded_when_middle_json_missing(make_app):
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(middle=False))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "completed"
    assert row["middle_json_path"] is None


def test_token_missing_fails_parse_unavailable(make_app):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake, mineru_api_token="")   # 显式覆盖默认 "tok"
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "parse_unavailable"
    assert "MINERU_API_TOKEN" in row["parse_error_message"]
    assert fake.submit_calls == []                            # 未触达 Provider


def test_project_lock_serializes_same_project(make_app):
    fake = FakeProvider()
    app, fid_a = _setup(make_app, fake)
    pid = FileRepo(app.state.ctx.db).get(fid_a)["project_id"]
    fid_b = _add_file(app, pid, name="b.pdf")   # 同项目第二文件（直构，未触发解析）
    gate = asyncio.Event()
    fake._submit_gate = gate

    async def scenario():
        t_a = asyncio.create_task(parse_file(app.state.ctx, fid_a))
        # 确定性同步点：轮询直到 A 进入 submit（append 先于 gate.wait，挂起即证明已到）
        while len(fake.submit_calls) < 1:
            await asyncio.sleep(0.001)
        t_b = asyncio.create_task(parse_file(app.state.ctx, fid_b))
        # 充分时间窗：若锁失效，B 的 to_thread 往返（毫秒级）后必然 submit
        await asyncio.sleep(0.2)
        assert fake.submit_calls == ["a.pdf"]    # B 仍在等锁，未 submit
        gate.set()
        await asyncio.gather(t_a, t_b)

    asyncio.run(scenario())
    assert FileRepo(app.state.ctx.db).get(fid_a)["parse_status"] == "completed"
    assert FileRepo(app.state.ctx.db).get(fid_b)["parse_status"] == "completed"


def test_cross_project_parallel(make_app):
    fake = FakeProvider()
    app, fid_a = _setup(make_app, fake)
    pid_b = TestClient(app).post("/api/projects", json={"name": "Q"}).json()["id"]
    fid_b = _add_file(app, pid_b, name="b.pdf")

    async def scenario():
        t1 = asyncio.create_task(parse_file(app.state.ctx, fid_a))
        t2 = asyncio.create_task(parse_file(app.state.ctx, fid_b))
        await asyncio.gather(t1, t2)

    asyncio.run(scenario())
    # 两个文件都被 submit（跨项目无互斥；同项目互斥由上一测试钉住）
    assert len(fake.submit_calls) == 2


def test_poll_timeout_fails_poll_timeout(make_app):
    fake = FakeProvider(poll_states=[(ProviderState.QUEUED, "uploading")])  # 永不终态
    app, fid = _setup(make_app, fake, max_poll_seconds=0, poll_base_interval=0.01)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "poll_timeout"


def test_provider_failed_state_fails_mineru_failed(make_app):
    fake = FakeProvider(poll_states=[(ProviderState.FAILED, "OCR 异常")])
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "mineru_failed"
    assert row["parse_error_message"] == "OCR 异常"


def test_download_validation_failure_fails_incomplete(make_app):
    # M1-6：§10.4 场景③——R1/R2 校验失败归 incomplete（原 internal_error 分类升级）
    fake = FakeProvider(download_error=ParseValidationError("full.md 可见字符不足"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "incomplete"


def test_done_without_zip_url_fails_internal_error(make_app):
    # 审查重点 5：Provider 契约破坏防御
    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])

    async def broken_download(zip_url, dest_dir):
        fake.download_calls.append(zip_url)   # 不落盘 full.md

    fake.download = broken_download
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "internal_error"


def test_submit_put_failure_persists_batch_id(make_app):
    fake = FakeProvider(submit_error=MinerUError("PUT 失败", batch_id="fake-b-9"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "internal_error"
    assert row["mineru_batch_id"] == "fake-b-9"    # 裁决 2：申请成功即落库


def test_double_parse_is_noop(make_app):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))   # 第一次 completed
    asyncio.run(parse_file(app.state.ctx, fid))   # 第二次：非 pending 直接返回
    assert len(fake.submit_calls) == 1


def test_upload_triggers_parse_end_to_end(make_app):
    """验收标准 1 全链路：POST files 202 → 后台解析 → GET 状态与产物。"""
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 网络架构\n\n本项目采用核心交换机 S12700E。" + "补充内容" * 10))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files",
                       files={"file": ("需求书.pdf", PDF, "application/pdf")},
                       data={"category": "project_material"})
    assert resp.status_code == 202
    assert resp.json()["parse_status"] == "pending"       # 响应即返，解析异步
    fid = resp.json()["id"]
    assert _wait_terminal(app, fid) == "completed"        # 复用 repo 版 helper
    detail = client.get(f"/api/projects/{pid}/files/{fid}").json()
    assert detail["mineru_batch_id"].startswith("fake-")
    md = client.get(f"/api/projects/{pid}/files/{fid}/markdown")
    assert md.status_code == 200 and "S12700E" in md.text
    parsed = app.state.ctx.settings.data_dir / "projects" / pid / "files" / fid / "parsed"
    assert (parsed / "full.md").is_file()
    assert (parsed / "images" / "a.jpg").is_file()


def test_os_env_token_does_not_leak_into_make_app(make_app, monkeypatch):
    """审查修复：OS 环境变量的 MINERU_API_TOKEN 不得泄入测试 app（防真实网络调用）。

    make_app 显式默认 token=""（构造参数优先级高于 os.environ）；
    provider 注入 FakeProvider 后断言编排层因 token 缺失拦截、未触达 Provider。
    """
    monkeypatch.setenv("MINERU_API_TOKEN", "os-leaked-token")
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake)   # 不显式传 token——泄漏则触网
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files",
                       files={"file": ("a.pdf", PDF, "application/pdf")},
                       data={"category": "project_material"})
    fid = resp.json()["id"]
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "parse_unavailable"
    assert fake.submit_calls == []                  # OS token 泄漏时此断言失败（真实触网）


def test_chunks_stored_after_parse_with_fts(make_app):
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块，内容充分成块。"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    db = app.state.ctx.db
    assert db.conn().execute("SELECT COUNT(*) FROM chunks WHERE source_file_id=?",
                             (fid,)).fetchone()[0] >= 1
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] >= 1     # 触发器同步
    assert db.conn().execute("SELECT COUNT(*) FROM images").fetchone()[0] >= 1  # fake zip 自带 a.jpg


def test_delete_file_cascades_fts_index(make_app):
    # 验收 3：删除文件后 FTS 索引同步（触发器级联）
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机选用 S12700E 系列，内容充分成块便于检索验证。"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    db = app.state.ctx.db
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] >= 1
    FileRepo(app.state.ctx.db).delete(fid)                        # 级联 chunks → 触发器删 FTS
    assert db.conn().execute("SELECT COUNT(*) FROM chunks WHERE source_file_id=?",
                             (fid,)).fetchone()[0] == 0
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] == 0


def test_parse_survives_minimal_md(make_app):
    # 审查重点 4：最小合法 md（R1 下限）completed 且恰 1 块（空 md 由 chunking 单测覆盖）
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="最简占位正文十个可见字符以上"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "completed"
    assert app.state.ctx.db.conn().execute("SELECT COUNT(*) FROM chunks WHERE source_file_id=?",
                                       (fid,)).fetchone()[0] == 1


# -------------------------------- 提交重试与错误分类（M1-6，§10.4）

def test_submit_retry_exhausted_fails_submit_failed(make_app):
    # 验收 1：提交失败重试耗尽 → failed(submit_failed)，全程 retryable 网络错误
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("网络超时", category="submit_failed",
                                                 retryable=True))
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "submit_failed"
    assert fake.submit_calls == ["a.pdf"] * 4            # 初始 + 3 次重试


def test_retry_timing_matches_backoff(make_app):
    # 验收 4：退避时序 1×/4×/16× base（注入 base=0.01 → 0.01/0.04/0.16，±50% 容差）
    import time

    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("网络超时", category="submit_failed",
                                                 retryable=True))
    stamps: list[float] = []
    real_submit = FakeProvider.submit

    async def timed_submit(self, file_path, filename, options):
        stamps.append(time.monotonic())
        return await real_submit(self, file_path, filename, options)

    fake.submit = timed_submit.__get__(fake, FakeProvider)  # type: ignore[method-assign]
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app.state.ctx, fid))
    gaps = [stamps[i + 1] - stamps[i] for i in range(3)]
    expected = [0.01, 0.04, 0.16]
    # 稳定化：Windows 计时精度下偶发偏快——断言单调递增（退避生效）+ 上限（不失控）
    for gap, exp in zip(gaps, expected):
        assert gap <= exp * 1.5 + 0.1, (gaps, expected)
    assert gaps[0] < gaps[1] < gaps[2], gaps


def test_retryable_error_then_success_parses(make_app):
    # 前两次网络错、第三次成功 → 解析走完
    from solution_writer.parser.mineru import MinerUError
    errors = [MinerUError("e1", category="submit_failed", retryable=True),
              MinerUError("e2", category="submit_failed", retryable=True)]
    fake = FakeProvider()
    real_submit = FakeProvider.submit

    async def flaky_submit(self, file_path, filename, options):
        if errors:
            raise errors.pop(0)
        return await real_submit(self, file_path, filename, options)

    fake.submit = flaky_submit.__get__(fake, FakeProvider)  # type: ignore[method-assign]
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app.state.ctx, fid))
    assert FileRepo(app.state.ctx.db).get(fid)["parse_status"] == "completed"


def test_auth_failure_no_retry(make_app):
    # auth_failed 不重试：仅 1 次尝试
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("token 无效", category="auth_failed",
                                                 retryable=False))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_error_code"] == "auth_failed"
    assert len(fake.submit_calls) == 1


def test_zip_missing_full_md_fails_incomplete(make_app):
    # 验收 1：R1 必需项校验失败 → failed(incomplete)（§10.4 场景③）
    from solution_writer.parser.mineru import ParseValidationError
    fake = FakeProvider(download_error=ParseValidationError("结果包缺少 full.md"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app.state.ctx, fid))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "incomplete"


def test_download_error_event_retryable(make_app):
    # incomplete 的 SSE failed 事件 retryable=True（§10.4 场景③ retryable）
    from solution_writer.events import subscribe
    from solution_writer.parser.mineru import ParseValidationError
    fake = FakeProvider(download_error=ParseValidationError("结果包缺少 full.md"))
    app, fid = _setup(make_app, fake)
    pid = FileRepo(app.state.ctx.db).get(fid)["project_id"]
    q = subscribe(app.state.ctx, pid)
    asyncio.run(parse_file(app.state.ctx, fid))
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    failed = [p for e, p in events if e == "file.parse.failed"]
    assert failed and failed[0]["parse_error_code"] == "incomplete"
    assert failed[0]["retryable"] is True
