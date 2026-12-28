"""项目端点（docs/m1-design.md §5.3）。"""

import shutil
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator

from solution_writer.api.deps import get_db, get_settings
from solution_writer.api.errors import ApiError
from solution_writer.config import Settings
from solution_writer.db import Database
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo

router = APIRouter()


class ProjectBody(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name 不能为空")
        return v


@router.post("", status_code=201)
def create_project(body: ProjectBody, db: Annotated[Database, Depends(get_db)]) -> dict:
    return ProjectRepo(db).create(body.name)


@router.get("")
def list_projects(db: Annotated[Database, Depends(get_db)]) -> dict:
    items = ProjectRepo(db).list()
    return {"items": items, "total": len(items)}


@router.get("/{project_id}")
def get_project(project_id: str, db: Annotated[Database, Depends(get_db)]) -> dict:
    project = ProjectRepo(db).get(project_id)
    if project is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    project["files"] = ProjectRepo(db).file_stats(project_id)
    return project


@router.patch("/{project_id}")
def update_project(
    project_id: str,
    body: ProjectBody,
    db: Annotated[Database, Depends(get_db)],
) -> dict:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    return ProjectRepo(db).update(project_id, body.name)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    if FileRepo(db).count_non_terminal(project_id) > 0:
        raise ApiError(
            409, "project_busy", "项目存在非终态解析文件，不能删除"
        )
    shutil.rmtree(settings.data_dir / "projects" / project_id, ignore_errors=True)
    ProjectRepo(db).delete(project_id)
