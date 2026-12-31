"""写作侧重启恢复测试（docs/m2-design.md §5.5；切片 1 验收=重启恢复骨架）。"""
import time

from fastapi.testclient import TestClient

from solution_writer.db import new_id
from solution_writer.parser.base import ProviderState
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.writing_recovery import reconcile_writing_on_startup
from tests.fakes import FakeProvider
from tests.test_sse_endpoint import _add_file

_APP_KW = {"mineru_api_token": "tok", "poll_base_interval": 0.01}
T = "2026-12-31T00:00:00Z"


def _chapter(db, pid, order=1, status="writing", content=""):
    cid = new_id()
    db.conn().execute(
        "INSERT INTO chapters (id, project_id, order_index, title, level, status,"
        " content_md, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, pid, order, f"章{order}", 1, status, content, T, T))
    return cid


def test_running_runs_and_writing_chapters_fail_interrupted(make_app):
    app = make_app(**_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)
    cid = _chapter(app.state.ctx.db, pid, status="writing", content="部分正文")
    run = RunsRepo(app.state.ctx.db).create(pid, "chapter", chapter_id=cid)

    reconcile_writing_on_startup(app.state.ctx)              # 同步状态迁移

    run_row = RunsRepo(app.state.ctx.db).get(run["id"])
    assert run_row["status"] == "failed"
    assert run_row["error_code"] == "interrupted"
    assert "重启" in run_row["error_message"]
    ch = ChaptersRepo(app.state.ctx.db).get(cid)
    assert ch["status"] == "failed" and ch["error_code"] == "interrupted"
    assert ch["truncated"] == 1 and ch["content_md"] == "部分正文"   # 部分正文保留（§5.5）


def test_recovery_does_not_touch_terminal_or_parse(make_app):
    # 审查重点 3：恢复只动 writing/running——终态不动、M1 解析路径不触发
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    _add_file(app, pid, "f1", status="completed")
    cid = _chapter(app.state.ctx.db, pid, status="confirmed")
    done_run = RunsRepo(app.state.ctx.db).create(pid, "outline")
    RunsRepo(app.state.ctx.db).mark_finished(done_run["id"], "succeeded")

    reconcile_writing_on_startup(app.state.ctx)              # 同步状态迁移

    assert ChaptersRepo(app.state.ctx.db).get(cid)["status"] == "confirmed"
    assert RunsRepo(app.state.ctx.db).get(done_run["id"])["status"] == "succeeded"
    assert fake.submit_calls == []                            # 不触发 M1 解析


def test_lifespan_runs_writing_recovery_before_parse(make_app):
    # 审查重点 5：lifespan 内先写作恢复后解析对账（§5.5 顺序）——两者都执行的集成验证
    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])
    app = make_app(provider_factory=lambda: fake, **_APP_KW)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    fid = _add_file(app, pid)                                  # pending → 解析对账重新触发
    cid = _chapter(app.state.ctx.db, pid, status="writing")
    run = RunsRepo(app.state.ctx.db).create(pid, "chapter")

    with TestClient(app):                                      # lifespan：先写作恢复、后解析对账
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ch = ChaptersRepo(app.state.ctx.db).get(cid)
            f = FileRepo(app.state.ctx.db).get(fid)
            if ch["status"] == "failed" and f["parse_status"] == "completed":
                break
            time.sleep(0.01)
    assert ChaptersRepo(app.state.ctx.db).get(cid)["status"] == "failed"      # 写作恢复执行
    assert FileRepo(app.state.ctx.db).get(fid)["parse_status"] == "completed"  # 解析对账执行
    assert RunsRepo(app.state.ctx.db).get(run["id"])["status"] == "failed"
