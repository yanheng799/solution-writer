"""SSE 事件名单一事实源（D47）。

- EMITTED_EVENTS：业务代码经 solution_writer.events.publish 广播的名字，
  与 publish 调用点由 tests/test_sse_contract.py 做双向扫描对齐；
- TRANSPORT_EVENTS：sse.py 端点自行成帧的传输层名，不经 publish。

前端 client.ts 订阅必须等于 EMITTED_EVENTS ∪ {connected}；mock.ts 广播
必须是 EMITTED_EVENTS 子集。'sse.error' 为前端本地断线标记（EventSource
onerror 合成），不属于线协议。新增/改名事件必须先改本模块再过契约测试。
"""

__all__ = ["EMITTED_EVENTS", "TRANSPORT_EVENTS"]

EMITTED_EVENTS = frozenset({
    "project.stage",
    "file.parse.status",
    "file.parse.progress",
    "file.parse.completed",
    "file.parse.failed",
    "params.extract.started",
    "params.extract.completed",
    "params.extract.failed",
    "params.updated",
    "outline.started",
    "outline.completed",
    "outline.failed",
    "outline.confirmed",
    "chapter.started",
    "chapter.delta",
    "chapter.review",
    "chapter.awaiting_confirm",
    "chapter.failed",
    "chapter.confirmed",
    "chapter.rechecked",
    "chapter.stale",
    "experience.distilled",
})

TRANSPORT_EVENTS = frozenset({"connected", "heartbeat"})
