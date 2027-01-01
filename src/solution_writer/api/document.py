"""document 汇总端点（docs/m2-design.md §6.3；裁决 9）。注册前缀 /api。"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse

from solution_writer.api.deps import get_ctx, get_db
from solution_writer.api.errors import ApiError
from solution_writer.api.guards import ensure_stage
from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.document import assemble_document

router = APIRouter()


@router.get("/projects/{project_id}/document")
async def get_document(
    project_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> PlainTextResponse:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    ensure_stage(ctx, project_id, {"writing", "completed"})

    def _load() -> tuple[list[dict], list[dict]]:
        rows = ChaptersRepo(db).list_full(project_id)
        return rows, [r for r in rows if r["status"] != "confirmed"]

    rows, blocked = await asyncio.to_thread(_load)
    if not rows:
        raise ApiError(409, "chapters_not_confirmed", "项目暂无章节，无法生成汇总")
    if blocked:
        detail = "、".join(f"{r['title']}({r['status']})" for r in blocked)
        raise ApiError(409, "chapters_not_confirmed", f"存在未确认章节: {detail}")
    return PlainTextResponse(assemble_document(rows),
                             media_type="text/markdown; charset=utf-8")
