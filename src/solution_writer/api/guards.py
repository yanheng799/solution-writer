"""端点门禁辅助（docs/m2-design.md §5.1——阶段是门禁而非真相）。"""

from solution_writer.api.errors import ApiError
from solution_writer.app_context import AppContext
from solution_writer.repositories.projects import ProjectRepo

__all__ = ["ensure_stage"]


def ensure_stage(ctx: AppContext, project_id: str, allowed: set[str]) -> str:
    """当前 stage ∈ allowed 则返回之，否则 409 project_stage_invalid（message 含当前阶段）。"""
    stage = ProjectRepo(ctx.db).get_stage(project_id)
    if stage not in allowed:
        raise ApiError(409, "project_stage_invalid",
                       f"当前阶段为 {stage}，此操作允许：{sorted(allowed)}")
    return stage
