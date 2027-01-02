"""章节 skill 覆盖度（只读；M4 切片 1）。

返回每章/每节命中的 skill 路径与层数，供大纲视图显示"章/节/继承/缺"。
未配置 `skills_template` 时返回 enabled=false，前端不显示任何 skill 标记。
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends

from solution_writer.api.deps import get_ctx
from solution_writer.api.errors import ApiError
from solution_writer.app_context import AppContext
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.skills import (
    DEFAULT_TEMPLATE_ROOT,
    SkillStore,
    build_coverage,
    chapter_titles_from_outline,
)

router = APIRouter()


@router.get("/projects/{project_id}/skills")
async def skill_coverage(project_id: str,
                         ctx: Annotated[AppContext, Depends(get_ctx)]) -> dict:
    if await asyncio.to_thread(ProjectRepo(ctx.db).get, project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    template = (ctx.settings.skills_template or "").strip()
    procedure = (ctx.settings.skills_procedure or "").strip()
    if not template:
        return {"enabled": False, "template": "", "procedure": procedure, "items": []}

    outline = await asyncio.to_thread(OutlinesRepo(ctx.db).get, project_id)
    outline_md = outline["content_md"] if outline else ""
    rows = await asyncio.to_thread(ChaptersRepo(ctx.db).list_toc, project_id)
    titles = [row["title"] for row in rows] or chapter_titles_from_outline(outline_md)
    store = SkillStore.load(DEFAULT_TEMPLATE_ROOT, template, procedure or None)
    items = await asyncio.to_thread(build_coverage, store, outline_md, titles)
    return {"enabled": True, "template": template, "procedure": procedure, "items": items}
