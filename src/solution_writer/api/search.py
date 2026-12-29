"""检索端点（docs/m1-design.md §5.3——通道二 ranked 检索的 API 入口）。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from solution_writer.api.deps import get_db
from solution_writer.api.errors import ApiError
from solution_writer.db import Database
from solution_writer.domain.models import CATEGORIES
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.search import search_project

router = APIRouter()


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)
    category: str | None = None


@router.post("")
def search_ranked(
    project_id: str,
    body: SearchRequest,
    db: Annotated[Database, Depends(get_db)],
) -> dict:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    if body.category is not None and body.category not in CATEGORIES:
        raise ApiError(422, "invalid_category",
                       f"category 必须是 {sorted(CATEGORIES)} 之一")
    hits = search_project(db, project_id, body.query, top_k=body.top_k,
                          category=body.category)
    return {"hits": hits}
