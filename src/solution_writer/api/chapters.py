"""章节端点（docs/m2-design.md §6.3——列表/详情/generate/confirm/recheck）。

端点形态与 api/outline.py 同型：async def + to_thread + 协程内 publish；
generate 受理走单事务 accept_chapter_generate（§5.5 拒绝而非排队）。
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
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.experiences import (
    run_experience_distill,
    trigger_chapter_distill,
)
from solution_writer.services.ingest import get_project_lock
from solution_writer.services.summary import regenerate_summary
from solution_writer.services.writing import (
    accept_chapter_generate,
    chapter_detail,
    chapter_list_item,
    run_chapter_generate,
)

router = APIRouter()

_GENERATABLE = ("pending", "failed", "awaiting_confirm", "stale")
_CONFIRMABLE = ("awaiting_confirm", "stale", "confirmed")


def _require_project(db: Database, project_id: str) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")


def _require_chapter(db: Database, project_id: str, chapter_id: str) -> dict:
    """取章并校验归属项目（跨项目按 404，与 params 端点同型）。"""
    row = ChaptersRepo(db).get(chapter_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "chapter_not_found", f"章节不存在: {chapter_id}")
    return row


class GenerateChapter(BaseModel):
    rewrite_instruction: str | None = None
    target_chars: int | None = None


class ConfirmChapter(BaseModel):
    content_md: str | None = None


class RecheckAll(BaseModel):
    confirm: bool


@router.get("")
async def list_chapters(project_id: str,
                        db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    rows = await asyncio.to_thread(ChaptersRepo(db).list_full, project_id)
    return {"items": [chapter_list_item(r) for r in rows]}


@router.get("/{chapter_id}")
async def get_chapter(project_id: str, chapter_id: str,
                      db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    row = await asyncio.to_thread(_require_chapter, db, project_id, chapter_id)
    reviews = await asyncio.to_thread(ChaptersRepo(db).list_reviews, chapter_id)
    return chapter_detail(row, reviews)


@router.post("/{chapter_id}/generate", status_code=202)
async def generate_chapter(
    project_id: str, chapter_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
    body: GenerateChapter | None = None,
) -> JSONResponse:
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"writing", "completed"})
    if not ctx.settings.dashscope_api_key:
        raise ApiError(503, "model_unavailable",
                       "DASHSCOPE_API_KEY 未配置：章节生成需要模型调用")
    body = body or GenerateChapter()
    if body.target_chars is not None and body.target_chars <= 0:
        raise ApiError(422, "validation_error", "target_chars 必须为正整数")
    chapter = await asyncio.to_thread(_require_chapter, db, project_id, chapter_id)
    if chapter["status"] == "confirmed":
        raise ApiError(409, "chapter_confirmed", "已确认章节不能重新生成")
    if chapter["status"] not in _GENERATABLE:
        raise ApiError(409, "chapter_busy", "章节生成在途")
    preceding = await asyncio.to_thread(ChaptersRepo(db).list_by_project, project_id)
    unconfirmed = [c["title"] for c in preceding
                   if c["order_index"] < chapter["order_index"]
                   and c["status"] != "confirmed"]
    if unconfirmed:
        raise ApiError(409, "chapter_out_of_order",
                         "前序章节未确认: " + "、".join(unconfirmed))
    # §5.5 拒绝而非排队：同步预检后一次 to_thread 受理，中间无 await 点
    if get_project_lock(ctx, project_id).locked():
        raise ApiError(409, "project_busy", "资料解析中，请稍后再试")
    accepted = await asyncio.to_thread(
        accept_chapter_generate, db, project_id, chapter_id,
        body.target_chars, body.rewrite_instruction)
    if accepted is None:
        raise ApiError(409, "chapter_busy", "同项目写作在途")
    if accepted["stage_changed"]:
        publish(ctx, project_id, "project.stage", {"stage": "writing"})
    return JSONResponse(
        status_code=202,
        content={"run_id": accepted["run"]["id"], "kind": "chapter",
                 "chapter_id": chapter_id, "status": "running"},
        background=BackgroundTask(run_chapter_generate, ctx, project_id,
                                  chapter_id, accepted["run"]["id"]))


@router.post("/{chapter_id}/confirm")
async def confirm_chapter(
    project_id: str, chapter_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
    body: ConfirmChapter | None = None,
) -> dict:
    """§11.7：采纳当前稿或编辑后确认；编辑 → 重算摘要（失败不阻断）；
    全部 confirmed → completed；按动作分流触发经验提炼（§12.1，轻任务）。
    """
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"writing", "completed"})
    body = body or ConfirmChapter()
    chapter = await asyncio.to_thread(_require_chapter, db, project_id, chapter_id)
    if chapter["status"] == "writing":
        raise ApiError(409, "chapter_busy", "章节生成在途，不能确认")
    if chapter["status"] not in _CONFIRMABLE:
        raise ApiError(409, "chapter_not_confirmable",
                         f"章节状态 {chapter['status']} 不可确认")
    if get_project_lock(ctx, project_id).locked():
        raise ApiError(409, "project_busy", "项目有重任务在途，不能确认章节")
    if await asyncio.to_thread(RunsRepo(db).find_running, project_id):
        raise ApiError(409, "project_busy", "生成任务在途，不能确认章节")
    edited = (body.content_md is not None
              and body.content_md != (chapter["content_md"] or ""))

    def _confirm() -> dict:
        conn = db.conn()
        repo = ChaptersRepo(db)
        conn.execute("BEGIN")
        try:
            fields = {"status": "confirmed", "stale_reasons_json": "[]"}
            if edited:
                fields["content_md"] = body.content_md
            repo.update(chapter_id, **fields)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return repo.get(chapter_id)

    row = await asyncio.to_thread(_confirm)
    summary_regenerated = False
    if edited:
        # 重算失败 → summary 保旧值（summary_stale 派生），不阻断确认
        summary_stale = await regenerate_summary(ctx, row)
        summary_regenerated = not summary_stale
        row = await asyncio.to_thread(ChaptersRepo(db).get, chapter_id)

    def _stage_after() -> bool:
        repo = ProjectRepo(db)
        counts = ChaptersRepo(db).counts(project_id)
        if counts["chapters_total"] > 0 and \
                counts["chapters_confirmed"] == counts["chapters_total"] and \
                repo.get_stage(project_id) != "completed":
            repo.set_stage(project_id, "completed")
            return True
        return False

    completed = await asyncio.to_thread(_stage_after)
    experience_run = await asyncio.to_thread(
        trigger_chapter_distill, ctx, project_id, row,
        (chapter["content_md"] or "") if edited else None)
    publish(ctx, project_id, "chapter.confirmed",
            {"chapter_id": chapter_id, "edited": edited,
             "summary_regenerated": summary_regenerated})
    if completed:
        publish(ctx, project_id, "project.stage", {"stage": "completed"})
    payload = {"chapter": chapter_list_item(row),
               "summary_regenerated": summary_regenerated,
               "experience_run_id": experience_run["id"] if experience_run else None}
    if experience_run:
        return JSONResponse(content=payload, background=BackgroundTask(
            run_experience_distill, ctx, project_id, experience_run["id"]))
    return payload


@router.post("/{chapter_id}/recheck")
async def recheck_chapter(
    project_id: str, chapter_id: str,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> dict:
    """§9.5 解除：人工复核 stale 章 → confirmed + reasons=[]（裁决 7）。

    不做 busy 门禁：recheck 只改 stale 章，与写作流水线（writing 章）不相交；
    不改 stage（completed 不回退、writing 不推进）。
    """
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"writing", "completed"})
    chapter = await asyncio.to_thread(_require_chapter, db, project_id, chapter_id)
    if chapter["status"] != "stale":
        raise ApiError(409, "chapter_not_stale",
                         f"章节状态 {chapter['status']} 非 stale，无需复核")
    row = await asyncio.to_thread(ChaptersRepo(db).update, chapter_id,
                                  status="confirmed", stale_reasons_json="[]")
    publish(ctx, project_id, "chapter.rechecked",
            {"chapter_ids": [chapter_id], "batch": False})
    return {"chapter": chapter_list_item(row)}


@router.post("/recheck-all")
async def recheck_all_chapters(
    project_id: str, body: RecheckAll,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[Database, Depends(get_db)],
) -> dict:
    """§6.3：批量复核全部 stale 章；confirm 必须显式 true（裁决 8）。"""
    _require_project(db, project_id)
    ensure_stage(ctx, project_id, {"writing", "completed"})
    if not body.confirm:
        raise ApiError(422, "validation_error", "recheck-all 须显式 confirm=true")

    def _recheck_all() -> list[str]:
        conn = db.conn()
        repo = ChaptersRepo(db)
        conn.execute("BEGIN")
        try:
            # 读取与更新同一事务快照：避免与并发参数联动的 stale 标记交错导致漏章
            rows = repo.list_by_status(project_id, "stale")
            for r in rows:
                repo.update(r["id"], status="confirmed", stale_reasons_json="[]")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return [r["id"] for r in rows]

    ids = await asyncio.to_thread(_recheck_all)
    if ids:
        publish(ctx, project_id, "chapter.rechecked",
                {"chapter_ids": ids, "batch": True})
    return {"rechecked": len(ids)}