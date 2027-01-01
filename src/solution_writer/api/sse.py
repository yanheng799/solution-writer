"""项目级 SSE 事件流端点（docs/m1-design.md §6）。

帧生成逻辑（event_frames async generator）与传输（StreamingResponse）解耦：
测试直接驱动 generator（喂事件、取帧、aclose 触发 finally 清理），端到端
仅保留一条真实传输层验证。

帧格式逐字 §6.2：id/event/data 三行 + 空行分隔；id 每连接从 0 起。
connected 快照在 subscribe 之后查询（裁决 2——订阅后事件不丢，快照尽力）。
heartbeat 分支顺带检查项目存在性：项目删除则服务端关闭流（§6.3 生命周期）。
Last-Event-ID 忽略（§6.3）：不读该头，重连即新连接（id 重置 + 新快照）。
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from solution_writer.api.deps import get_db
from solution_writer.api.errors import ApiError
from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.domain.models import BUSY_STATUSES
from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo

router = APIRouter()

__all__ = ["event_frames", "router"]


def _frame(event: str, payload: dict, seq: int) -> str:
    data = json.dumps(payload, ensure_ascii=False)          # 单行 JSON（审查重点 3）
    return f"id: {seq}\nevent: {event}\ndata: {data}\n\n"


async def event_frames(ctx: AppContext, project_id: str,
                       db: Database) -> AsyncIterator[str]:
    """SSE 帧生成器（可独立于 HTTP 传输驱动测试）。"""
    queue = subscribe(ctx, project_id)                  # 先订阅后查快照（裁决 2）
    seq = 0
    try:
        rows = await asyncio.to_thread(FileRepo(db).list_by_project, project_id)
        snapshot = [{"file_id": r["id"], "parse_status": r["parse_status"]}
                    for r in rows if r["parse_status"] in BUSY_STATUSES]
        # M2-5（§7）：connected 向后兼容扩展 project 键（stage/在途 run/章节计数）
        project_row = await asyncio.to_thread(ProjectRepo(db).get, project_id)
        running = await asyncio.to_thread(RunsRepo(db).find_running, project_id)
        counts = await asyncio.to_thread(ChaptersRepo(db).counts, project_id)
        run = running[0] if running else None
        project = {
            "stage": project_row["stage"] if project_row else None,
            "running": {"run_id": run["id"], "kind": run["kind"],
                        "chapter_id": run["chapter_id"]} if run else None,
            "counts": counts,
        }
        yield _frame("connected", {"snapshot": snapshot, "project": project}, seq)
        seq += 1
        while True:
            try:
                event, payload = await asyncio.wait_for(
                    queue.get(), timeout=ctx.settings.heartbeat_seconds)
                yield _frame(event, payload, seq)
            except TimeoutError:
                if not await asyncio.to_thread(ProjectRepo(db).get, project_id):
                    return                              # 项目已删除 → 服务端关流
                yield _frame("heartbeat", {}, seq)
            seq += 1
    finally:
        unsubscribe(ctx, project_id, queue)             # 断开即清理（审查重点 2）


@router.get("")
async def project_events(
    project_id: str,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
) -> StreamingResponse:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    ctx: AppContext = request.app.state.ctx
    return StreamingResponse(event_frames(ctx, project_id, db),
                             media_type="text/event-stream")
