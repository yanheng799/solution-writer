"""启动对账测试（docs/m1-design.md §10.3；验收 2 两分支）。"""
import asyncio
import time

from fastapi.testclient import TestClient

from solution_writer.parser.base import ProviderState
from solution_writer.parser.mineru import MinerUError
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.ingest import reconcile_on_startup
from tests.fakes import FakeProvider, make_parsed_zip
from tests.test_sse_endpoint import _add_file

_APP_KW = {"mineru_api_token": "tok", "poll_base_interval": 0.01}


async def _run_reconcile(app):
    tasks = reconcile_on_startup(app.state.ctx)
    if tasks:
        await asyncio.gather(*tasks)


def test_resume_polling_branch_uses_existing_batch(make_app):
    # uploaded/parsing+batch_id → 恢复轮询（不 submit），直接拉到 DONE → completed
    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.ctx.db).update(fid, parse_status="parsing", mineru_batch_id="old-batch")
    asyncio.run(_run_reconcile(app))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "completed"
    assert fake.submit_calls == []                        # 不重新提交（§10.3 不耗额度）


def test_pending_branch_retriggers(make_app):
    # pending → 重新触发全流程（新 submit），遗弃旧 batch 不恢复
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机内容，充分成块。"))
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.ctx.db).update(fid, mineru_batch_id="abandoned")   # pending + 旧 batch
    asyncio.run(_run_reconcile(app))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "completed"
    assert len(fake.submit_calls) == 1                    # 重新触发（新 batch_id 覆写）


def test_terminal_files_skipped(make_app):
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    _add_file(app, pid, "f1", status="completed")
    _add_file(app, pid, "f2", status="failed")
    asyncio.run(_run_reconcile(app))
    assert fake.submit_calls == []                        # 终态跳过


def test_resume_poll_failure_fails_gracefully(make_app):
    # 审查重点 2：恢复轮询中 poll 抛错 → 兜底 failed，不裸崩
    fake = FakeProvider()

    async def broken_poll(tid):
        raise MinerUError("batch 已失效", category="param_error")

    fake.poll = broken_poll
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.ctx.db).update(fid, parse_status="uploaded", mineru_batch_id="dead")
    asyncio.run(_run_reconcile(app))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "param_error"


def test_resume_token_missing_fails_parse_unavailable(make_app):
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake, poll_base_interval=0.01,
                   mineru_api_token="")
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.ctx.db).update(fid, parse_status="submitted", mineru_batch_id="b-1")
    asyncio.run(_run_reconcile(app))
    row = FileRepo(app.state.ctx.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "parse_unavailable"


def test_lifespan_runs_reconcile(make_app):
    # lifespan 集成：with TestClient 启动即对账（pending 文件被重新触发）
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n内容充分成块若干。"))
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)                             # pending
    with TestClient(app):                                 # lifespan 启动 → 对账
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if FileRepo(app.state.ctx.db).get(fid)["parse_status"] == "completed":
                break
            time.sleep(0.01)
    assert FileRepo(app.state.ctx.db).get(fid)["parse_status"] == "completed"
