"""项目级 SSE 事件广播总线（docs/m1-design.md §6.3）。

at-most-once：每订阅者一个有界 asyncio.Queue，满即丢（put_nowait + QueueFull
静默）。publish 只允许在事件循环协程体内调用（asyncio.Queue 非线程安全），
ingest 埋点均在协程体内、不经 to_thread。
"""

import asyncio

_MAX_QUEUE = 64

__all__ = ["publish", "subscribe", "unsubscribe"]


from solution_writer.app_context import AppContext


def _buses(ctx: AppContext) -> dict:
    return ctx.event_buses


def subscribe(ctx: AppContext, project_id: str, maxsize: int = _MAX_QUEUE) -> asyncio.Queue:
    buses = _buses(ctx)
    bus = buses.setdefault(project_id, {})
    q = asyncio.Queue(maxsize=maxsize)
    bus[id(q)] = q
    return q


def unsubscribe(ctx: AppContext, project_id: str, queue: asyncio.Queue) -> None:
    bus = _buses(ctx).get(project_id)
    if bus:
        bus.pop(id(queue), None)
        if not bus:
            _buses(ctx).pop(project_id, None)   # 空表回收（项目级 dict 不累积）


def publish(ctx: AppContext, project_id: str, event: str, payload: dict) -> None:
    for q in list(_buses(ctx).get(project_id, {}).values()):
        try:
            q.put_nowait((event, payload))
        except asyncio.QueueFull:
            pass                                # at-most-once（§6.3）
