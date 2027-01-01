"""大纲端点（docs/m2-design.md §6.3——generate/GET/PUT；confirm 任务 3 追加）。

端点形态与 api/params.py 同型：async def + to_thread + 协程内 publish（I3 模式）。
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from solution_writer.api.deps import get_ctx, get_db
from solution_writer.api.errors import ApiError
from solution_writer.api.guards import ensure_stage
from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.events import publish
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.experiences import (
    run_experience_distill,
    trigger_template_anchors,
)
from solution_writer.services.ingest import get_project_lock
from solution_writer.services.outline import (
    OutlineConflictError,
    OutlineParseError,
    confirm_outline,
    run_outline_generate,
)

router = APIRouter()


def _require_project(db: Database, project_id: str) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")


class PutOutline(BaseModel):
    content_md: str            # 空/纯空白由端点统一判 422 outline_empty（审查修复 M-3）


@router.post("/generate", status_code=202)
async def generate_outline(
    project_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> JSONResponse:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"outline_pending"})
    if not ctx.settings.dashscope_api_key:
        raise ApiError(503, "model_unavailable",
                       "DASHSCOPE_API_KEY 未配置：大纲生成需要模型调用")
    # §5.5 拒绝而非排队（与 extract 同型，裁决 9）
    if get_project_lock(ctx, project_id).locked():
        raise ApiError(409, "project_busy", "项目有重任务在途，请稍后再试")
    run = await asyncio.to_thread(RunsRepo(db).try_create, project_id, "outline")
    if run is None:
        raise ApiError(409, "outline_busy", "同项目大纲生成在途")
    return JSONResponse(
        status_code=202,
        content={"run_id": run["id"], "kind": "outline", "status": "running"},
        background=BackgroundTask(run_outline_generate, ctx, project_id,
                                  run["id"]))


@router.get("")
async def get_outline(project_id: str,
                      db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    row = await asyncio.to_thread(OutlinesRepo(db).get, project_id)
    if row is None:
        raise ApiError(404, "outline_not_found", "尚无大纲，请先生成或编辑")
    return {"content_md": row["content_md"], "status": row["status"],
            "version": row["version"], "updated_at": row["updated_at"]}


@router.put("")
async def put_outline(project_id: str, body: PutOutline,
                      ctx: Annotated[AppContext, Depends(get_ctx)],
                      db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"outline_pending", "writing", "completed"})
    if not body.content_md.strip():
        raise ApiError(422, "outline_empty", "大纲为空")

    def _put() -> dict:
        # 审查修复 I-1③：get+upsert 单事务（与生成/confirm 一致，防交错）
        conn = db.conn()
        conn.execute("BEGIN")
        try:
            repo = OutlinesRepo(db)
            cur = repo.get(project_id)
            version = cur["version"] if cur else 1     # §5.4：PUT 不增 version
            row = repo.upsert(project_id, body.content_md, "draft", version)
            conn.execute("COMMIT")
            return row
        except BaseException:
            conn.execute("ROLLBACK")
            raise

    row = await asyncio.to_thread(_put)
    return {"content_md": row["content_md"], "status": row["status"],
            "version": row["version"], "updated_at": row["updated_at"]}


@router.post("/confirm")
async def confirm(project_id: str,
                  ctx: Annotated[AppContext, Depends(get_ctx)],
                  db: Annotated[Database, Depends(get_db)]) -> dict:
    """§10.3 确认落 chapters（七步单事务）+ stage 迁移（裁决 4）+ SSE。"""
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"outline_pending", "writing", "completed"})
    # 审查修复 I-1②：生成/解析在途时拒绝确认（防止确认到从未见过的草稿）
    if get_project_lock(ctx, project_id).locked():
        raise ApiError(409, "project_busy", "项目有重任务在途，不能确认大纲")
    if await asyncio.to_thread(RunsRepo(db).find_running, project_id):
        raise ApiError(409, "project_busy", "生成任务在途，不能确认大纲")
    try:
        result = await asyncio.to_thread(confirm_outline, db, project_id)
    except OutlineParseError as e:
        raise ApiError(422, e.code, e.message) from None
    except OutlineConflictError as e:
        raise ApiError(409, "outline_conflict", str(e)) from None

    def _stage_after() -> str | None:
        repo = ProjectRepo(db)
        stage = repo.get_stage(project_id)
        # 裁决 4：outline_pending→writing；completed 且新增章→writing（§5.1 C1 修订）
        if stage == "outline_pending" or (stage == "completed"
                                          and result["created"] > 0):
            repo.set_stage(project_id, "writing")
            return "writing"
        return None

    new_stage = await asyncio.to_thread(_stage_after)
    anchor_run = await asyncio.to_thread(trigger_template_anchors, ctx, project_id)
    publish(ctx, project_id, "outline.confirmed",
            {"version": result["version"], "created": result["created"],
             "kept": result["kept"], "deleted": result["deleted"]})
    if new_stage:
        publish(ctx, project_id, "project.stage", {"stage": new_stage})
    if anchor_run:
        return JSONResponse(content=result, background=BackgroundTask(
            run_experience_distill, ctx, project_id, anchor_run["id"]))
    return result
