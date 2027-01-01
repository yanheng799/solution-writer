"""参数清单端点（docs/m2-design.md §6.3 params 六端点 + §5.1 门禁）。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from solution_writer.api.deps import get_ctx, get_db
from solution_writer.api.errors import ApiError
from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.events import publish
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.params import run_params_extract

router = APIRouter()


def _require_project(db: Database, project_id: str) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")


def _conflict_groups(db: Database, project_id: str) -> list[str]:
    rows = db.conn().execute(
        "SELECT canonical_name, unit FROM param_items WHERE project_id = ?"
        " GROUP BY canonical_name, unit HAVING COUNT(DISTINCT value) > 1",
        (project_id,)).fetchall()
    return [f"{r['canonical_name']}({r['unit'] or '无单位'})" for r in rows]


class NewParam(BaseModel):
    canonical_name: str
    value: str
    unit: str = ""
    note: str = ""


class PatchParam(BaseModel):
    status: str | None = None
    value: str | None = None
    unit: str | None = None
    canonical_name: str | None = None
    note: str | None = None


class ConfirmRequest(BaseModel):
    ack_empty: bool = False


@router.post("/extract", status_code=202)
def extract_params(
    project_id: str,
    request: Request,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> JSONResponse:
    from solution_writer.api.guards import ensure_stage

    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"materials", "params_pending"})
    if not ctx.settings.dashscope_api_key:
        raise ApiError(503, "model_unavailable",
                       "DASHSCOPE_API_KEY 未配置：参数抽取需要模型调用")
    if RunsRepo(db).find_running(project_id):
        raise ApiError(409, "params_busy", "同项目参数抽取在途")
    run = RunsRepo(db).create(project_id, "params_extract")
    publish(ctx, project_id, "params.extract.started", {"run_id": run["id"]})
    return JSONResponse(
        status_code=202,
        content={"run_id": run["id"], "kind": "params_extract", "status": "running"},
        background=BackgroundTask(run_params_extract, ctx, project_id, run["id"]))


@router.get("")
def list_params(project_id: str, db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    items = ParamsRepo(db).list_by_project(project_id)
    counts = ParamsRepo(db).counts_by_status(project_id)
    truncated_runs = db.conn().execute(
        "SELECT COALESCE(SUM(json_extract(meta_json, '$.truncated')), 0) AS t"
        " FROM writing_runs WHERE project_id = ? AND kind = 'params_extract'",
        (project_id,)).fetchone()[0]
    return {"stage": ProjectRepo(db).get_stage(project_id),
            "counts": counts,
            "conflict_group_count": len(_conflict_groups(db, project_id)),
            "truncated": truncated_runs,
            "items": items}


@router.post("", status_code=201)
def create_param(project_id: str, body: NewParam,
                 ctx: Annotated[AppContext, Depends(get_ctx)],
                 db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    item_id = ParamsRepo(db).bulk_insert_candidates(project_id, [
        {"canonical_name": body.canonical_name, "unit": body.unit,
         "value": body.value, "note": body.note, "source": "user"}])[0]
    # 用户新增固定 modified + source=user（§9.4）——bulk 默认 candidate，覆写
    item = ParamsRepo(db).update_item(item_id, status="modified") or \
        ParamsRepo(db).get(item_id)
    publish(ctx, project_id, "params.updated",
            {"item_id": item_id, "status": "modified",
             "counts": ParamsRepo(db).counts_by_status(project_id)})
    return item  # type: ignore[return-value]


@router.patch("/{item_id}")
def patch_param(project_id: str, item_id: str, body: PatchParam,
                ctx: Annotated[AppContext, Depends(get_ctx)],
                db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    item = ParamsRepo(db).get(item_id)
    if item is None or item["project_id"] != project_id:
        raise ApiError(404, "param_not_found", f"参数不存在: {item_id}")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    updated = ParamsRepo(db).update_item(item_id, **fields)
    if updated is None:
        raise ApiError(404, "param_not_found", f"参数不存在: {item_id}")
    publish(ctx, project_id, "params.updated",
            {"item_id": item_id, "status": updated["status"],
             "counts": ParamsRepo(db).counts_by_status(project_id)})
    return updated  # type: ignore[return-value]


@router.post("/accept-all")
def accept_all(project_id: str, ctx: Annotated[AppContext, Depends(get_ctx)],
               db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    n = ParamsRepo(db).accept_all_candidates(project_id)
    publish(ctx, project_id, "params.updated",
            {"item_id": None, "status": "confirmed",
             "counts": ParamsRepo(db).counts_by_status(project_id)})
    return {"confirmed": n}


@router.post("/confirm")
def confirm_params(project_id: str, body: ConfirmRequest,
                   ctx: Annotated[AppContext, Depends(get_ctx)],
                   db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    counts = ParamsRepo(db).counts_by_status(project_id)
    if counts["candidate"]:
        raise ApiError(409, "params_pending_items",
                       f"仍有 {counts['candidate']} 条候选未裁决")
    if counts["confirmed"] + counts["modified"] == 0 and not body.ack_empty:
        raise ApiError(409, "params_empty", "0 条可注入参数，须显式 ack_empty 确认")
    stage = ProjectRepo(db).set_stage(project_id, "outline_pending")
    publish(ctx, project_id, "project.stage", {"stage": "outline_pending"})
    return {"stage": stage["stage"], "confirmed": counts["confirmed"]}
