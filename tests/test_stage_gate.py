"""stage 门禁辅助测试（docs/m2-design.md §5.1/§5.6）。"""
import pytest

from solution_writer.api.errors import ApiError
from solution_writer.api.guards import ensure_stage
from solution_writer.repositories.projects import ProjectRepo


def test_allow_matching_stage(app):
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]   # 默认 materials
    assert ensure_stage(app.state.ctx, pid,
                        {"materials", "params_pending"}) == "materials"


def test_mismatch_raises_409_with_current_stage(app):
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    with pytest.raises(ApiError) as ei:
        ensure_stage(app.state.ctx, pid, {"writing"})
    assert ei.value.status_code == 409
    assert ei.value.code == "project_stage_invalid"
    assert "materials" in ei.value.message                  # message 含当前阶段


def test_stage_transition_via_repo(app):
    repo = ProjectRepo(app.state.ctx.db)
    pid = repo.create("P")["id"]
    repo.set_stage(pid, "params_pending")
    assert ensure_stage(app.state.ctx, pid, {"params_pending"}) == "params_pending"
