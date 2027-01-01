"""参数清单端点（docs/m2-design.md §6.3 params 六端点 + §5.1 门禁）。

审查修复（切片 2 审查轮）：
- I1：全部变更端点 ensure_stage 门禁（§6.2 允许 stage 列）；
- I2：PATCH 改值/单位 → status=modified + original_value 保留首次值（§5.2）；
- I3：变更端点 async def——repo 调用经 to_thread、publish 收回协程体内
  （events.py 线程约束）、busy 预检与 run 创建在同一事务（TOCTOU 收口）；
- I5：GET 返回结构化 citations + 逐项 conflict_group 派生；
- I7：UNIQUE/CHECK 违规 → 422 validation_error（§5.6）；status 用 Literal 值域；
- I8：冲突组/truncated 查询下沉 repository（D15），truncated 取最近成功 run。
"""

import asyncio
import json
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from solution_writer.api.deps import get_ctx, get_db
from solution_writer.api.errors import ApiError
from solution_writer.api.guards import ensure_stage
from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.events import publish
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.ingest import get_project_lock
from solution_writer.services.params import (
    link_stale_chapters,
    normalize_name,
    run_params_extract,
)

router = APIRouter()

ParamStatus = Literal["candidate", "confirmed", "modified", "rejected"]


def _require_project(db: Database, project_id: str) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")


def _item_public(row: dict, conflict_keys: set[tuple]) -> dict:
    """§6.3 item 形状：citations 解析为结构化数组、conflict_group 逐项派生。"""
    try:
        citations = json.loads(row.get("citations_json") or "[]")
    except ValueError:
        citations = []
    key = (row["canonical_name"], row["unit"])
    return {**{k: v for k, v in row.items() if k != "citations_json"},
            "citations": citations,
            "conflict_group": row["canonical_name"] if key in conflict_keys else None}


class NewParam(BaseModel):
    canonical_name: str = Field(min_length=1)
    value: str = Field(min_length=1)
    unit: str = ""
    note: str = ""


class PatchParam(BaseModel):
    status: ParamStatus | None = None
    value: str | None = None
    unit: str | None = None
    canonical_name: str | None = None
    note: str | None = None


class ConfirmRequest(BaseModel):
    ack_empty: bool = False


@router.post("/extract", status_code=202)
async def extract_params(
    project_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> JSONResponse:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"materials", "params_pending"})
    if not ctx.settings.dashscope_api_key:
        raise ApiError(503, "model_unavailable",
                       "DASHSCOPE_API_KEY 未配置：参数抽取需要模型调用")
    # §5.5 拒绝而非排队：解析在途（锁被占）→ project_busy；抽取在途 → params_busy。
    # 预检与 run 创建之间无 await 点（to_thread 内单事务完成检查+创建，I3/TOCTOU）。
    if get_project_lock(ctx, project_id).locked():
        raise ApiError(409, "project_busy", "资料解析中，请稍后再触发参数抽取")
    run = await asyncio.to_thread(RunsRepo(db).try_create, project_id, "params_extract")
    if run is None:
        raise ApiError(409, "params_busy", "同项目参数抽取在途")
    # started 事件由编排协程发布（协程体内，events 线程约束）
    return JSONResponse(
        status_code=202,
        content={"run_id": run["id"], "kind": "params_extract", "status": "running"},
        background=BackgroundTask(run_params_extract, ctx, project_id, run["id"]))


@router.get("")
async def list_params(project_id: str,
                      db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)

    def _load() -> dict:
        repo = ParamsRepo(db)
        items = repo.list_by_project(project_id)
        conflict_keys = repo.conflict_group_keys(project_id)
        meta = RunsRepo(db).latest_succeeded_meta(project_id, "params_extract") or {}
        return {"stage": ProjectRepo(db).get_stage(project_id),
                "counts": repo.counts_by_status(project_id),
                "conflict_group_count": len(conflict_keys),
                # §6.3：truncated = 本次（最近一次成功）抽取被截断丢弃的候选数
                "truncated": int(meta.get("truncated", 0)),
                "items": [_item_public(r, conflict_keys) for r in items]}

    return await asyncio.to_thread(_load)


@router.post("", status_code=201)
async def create_param(project_id: str, body: NewParam,
                       ctx: Annotated[AppContext, Depends(get_ctx)],
                       db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"params_pending", "writing", "completed"})
    name = normalize_name(body.canonical_name)

    def _create() -> dict:
        # 用户新增固定 modified + source=user（§9.4）；单条 INSERT 原子落库
        return ParamsRepo(db).create_user_item(
            project_id, canonical_name=name, value=body.value,
            unit=body.unit.strip(), note=body.note)

    try:
        item = await asyncio.to_thread(_create)
    except sqlite3.IntegrityError as e:
        raise ApiError(422, "validation_error",
                       f"参数冲突或取值非法: {e}") from None
    publish(ctx, project_id, "params.updated",
            {"item_id": item["id"], "status": "modified",
             "counts": await asyncio.to_thread(ParamsRepo(db).counts_by_status,
                                               project_id)})
    return _item_public(item, set())


@router.patch("/{item_id}")
async def patch_param(project_id: str, item_id: str, body: PatchParam,
                      ctx: Annotated[AppContext, Depends(get_ctx)],
                      db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"params_pending", "writing", "completed"})

    def _patch() -> tuple[dict, list[dict]]:
        conn = db.conn()
        repo = ParamsRepo(db)
        item = repo.get(item_id)
        if item is None or item["project_id"] != project_id:
            raise ApiError(404, "param_not_found", f"参数不存在: {item_id}")
        fields = {k: v for k, v in body.model_dump().items() if v is not None}
        # §5.2（审查修复 I2）：改值/单位 → modified，original_value 保留首次抽取值
        value_changed = (("value" in fields and fields["value"] != item["value"])
                         or ("unit" in fields and fields["unit"] != item["unit"]))
        if value_changed and "status" not in fields:
            fields["status"] = "modified"
            if item["original_value"] is None:
                fields["original_value"] = item["value"]
        if "canonical_name" in fields:
            fields["canonical_name"] = normalize_name(fields["canonical_name"])
        # §9.5 触发判定用变更前快照（裁决 2）；参数更新与联动同事务（裁决 1）
        key_changed = any(k in fields and fields[k] != item[k]
                          for k in ("value", "unit", "canonical_name"))
        conn.execute("BEGIN")
        try:
            updated = repo.update_item(item_id, **fields)
            if updated is None:
                raise ApiError(404, "param_not_found", f"参数不存在: {item_id}")
            hits: list[dict] = []
            # 联动还要求本次 PATCH 未把状态改为 rejected/candidate：此时参数已退出
            # 写作注入，章节不该因它失效（§9.5「candidate/rejected 项不联动」）
            if (key_changed and item["status"] in ("confirmed", "modified")
                    and fields.get("status") not in ("rejected", "candidate")
                    and ProjectRepo(db).get_stage(project_id)
                    in ("writing", "completed")):
                hits = link_stale_chapters(db, project_id, item, updated)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return updated, hits

    try:
        updated, stale_hits = await asyncio.to_thread(_patch)
    except sqlite3.IntegrityError as e:
        # §5.6：UNIQUE 冲突转业务错误（message 指出冲突项）
        raise ApiError(422, "validation_error",
                       f"与既有参数冲突（同名同单位同值已存在）: {e}") from None
    publish(ctx, project_id, "params.updated",
            {"item_id": item_id, "status": updated["status"],
             "counts": await asyncio.to_thread(ParamsRepo(db).counts_by_status,
                                               project_id)})
    for h in stale_hits:
        publish(ctx, project_id, "chapter.stale",
                {"chapter_id": h["chapter_id"],
                 "reasons": [{k: h["reason"][k]
                              for k in ("param_id", "name",
                                        "old_value", "new_value")}]})
    return _item_public(updated, set())


@router.post("/accept-all")
async def accept_all(project_id: str,
                     ctx: Annotated[AppContext, Depends(get_ctx)],
                     db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"params_pending"})
    n = await asyncio.to_thread(ParamsRepo(db).accept_all_candidates, project_id)
    # 批量语义：item_id 置 null，counts 为准（§7 单条 payload 的批量扩展）
    publish(ctx, project_id, "params.updated",
            {"item_id": None, "status": "confirmed",
             "counts": await asyncio.to_thread(ParamsRepo(db).counts_by_status,
                                               project_id)})
    return {"confirmed": n}


@router.post("/confirm")
async def confirm_params(project_id: str, body: ConfirmRequest,
                         ctx: Annotated[AppContext, Depends(get_ctx)],
                         db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"params_pending"})

    def _confirm() -> tuple[dict, int]:
        repo = ParamsRepo(db)
        counts = repo.counts_by_status(project_id)
        if counts["candidate"]:
            raise ApiError(409, "params_pending_items",
                           f"仍有 {counts['candidate']} 条候选未裁决")
        injectable = counts["confirmed"] + counts["modified"]
        if injectable == 0 and not body.ack_empty:
            raise ApiError(409, "params_empty",
                           "0 条可注入参数，须显式 ack_empty 确认")
        stage = ProjectRepo(db).set_stage(project_id, "outline_pending")
        return stage, injectable

    stage, injectable = await asyncio.to_thread(_confirm)
    publish(ctx, project_id, "project.stage", {"stage": "outline_pending"})
    # confirmed 口径 = 可注入写作上下文的参数数（confirmed + modified，§9.4）
    return {"stage": stage["stage"], "confirmed": injectable}
