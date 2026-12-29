"""项目级 SSE 事件流端点（docs/m1-design.md §6）。

帧格式逐字 §6.2：id/event/data 三行 + 空行分隔；id 每连接从 0 起。
connected 快照在 subscribe 之后查询（裁决 2——订阅后事件不丢，快照尽力）。
heartbeat 分支顺带检查项目存在性：项目删除则服务端关闭流（§6.3 生命周期）。
Last-Event-ID 忽略（§6.3）：不读该头，重连即新连接（id 重置 + 新快照）。
"""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from solution_writer.api.deps import get_db
from solution_writer.api.errors import ApiError
from solution_writer.db import Database
from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.files import NON_TERMINAL_STATUSES, FileRepo
from solution_writer.repositories.projects import ProjectRepo

router = APIRouter()

HEARTBEAT_SECONDS = 15.0   # §6.2 逐字；测试 monkeypatch 注入小值

__all__ = ["HEARTBEAT_SECONDS", "router"]


def _frame(event: str, payload: dict, seq: int) -> str:
    data = json.dumps(payload, ensure_ascii=False)          # 单行 JSON（审查重点 3）
    return f"id: {seq}\nevent: {event}\ndata: {data}\n\n"


@router.get("")
async def project_events(
    project_id: str,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
) -> StreamingResponse:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")
    ctx = request.app.state.ctx

    async def stream():
        queue = subscribe(ctx, project_id)                  # 先订阅后查快照（裁决 2）
        seq = 0
        try:
            rows = await asyncio.to_thread(FileRepo(db).list_by_project, project_id)
            snapshot = [{"file_id": r["id"], "parse_status": r["parse_status"]}
                        for r in rows if r["parse_status"] in NON_TERMINAL_STATUSES]
            yield _frame("connected", {"snapshot": snapshot}, seq)
            seq += 1
            while True:
                try:
                    event, payload = await asyncio.wait_for(
                        queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield _frame(event, payload, seq)
                except TimeoutError:
                    if not await asyncio.to_thread(ProjectRepo(db).get, project_id):
                        return                              # 项目已删除 → 服务端关流
                    yield _frame("heartbeat", {}, seq)
                seq += 1
        finally:
            unsubscribe(ctx, project_id, queue)             # 断开即清理（审查重点 2）

    return StreamingResponse(stream(), media_type="text/event-stream")
