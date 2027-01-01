"""经验只读端点（docs/m2-design.md §6.3；M2 不提供编辑/删除，§19）。

项目级列表 + 全局查询（scope 仅 global，裁决 10）。注册前缀 /api。
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends

from solution_writer.api.deps import get_db
from solution_writer.api.errors import ApiError
from solution_writer.db import Database
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.projects import ProjectRepo

router = APIRouter()

_FIELDS = ("id", "scope", "category", "content", "source",
           "source_chapter_id", "adopt_count", "updated_at")


def _item(row: dict) -> dict:
    return {k: row[k] for k in _FIELDS}


@router.get("/projects/{project_id}/experiences")
async def list_project_experiences(project_id: str,
                                   db: Annotated[Database, Depends(get_db)]) -> dict:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    rows = await asyncio.to_thread(ExperiencesRepo(db).list_by_project, project_id)
    return {"items": [_item(r) for r in rows]}


@router.get("/experiences")
async def list_global_experiences(
    db: Annotated[Database, Depends(get_db)],
    scope: str = "global", category: str | None = None, limit: int = 20,
) -> dict:
    if scope != "global":
        raise ApiError(422, "validation_error", "scope 仅支持 global")
    if limit <= 0:
        raise ApiError(422, "validation_error", "limit 必须为正整数")
    rows = await asyncio.to_thread(ExperiencesRepo(db).list_global, limit, category)
    return {"items": [_item(r) for r in rows]}