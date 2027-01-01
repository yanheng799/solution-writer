"""events 广播总线测试（docs/m1-design.md §6.3 at-most-once）。"""
import asyncio

from solution_writer.app_context import AppContext
from solution_writer.events import publish, subscribe, unsubscribe


def _ctx_with_buses() -> AppContext:
    return AppContext(db=None, settings=None, parser_provider_factory=None,
                      model_factory=None)


def test_subscribers_receive_published_events():
    ctx = _ctx_with_buses()
    q1 = subscribe(ctx, "p1")
    q2 = subscribe(ctx, "p1")
    publish(ctx, "p1", "file.parse.status", {"file_id": "f1"})
    assert q1.get_nowait() == ("file.parse.status", {"file_id": "f1"})
    assert q2.get_nowait() == ("file.parse.status", {"file_id": "f1"})


def test_projects_are_isolated():
    ctx = _ctx_with_buses()
    qa = subscribe(ctx, "pa")
    qb = subscribe(ctx, "pb")
    publish(ctx, "pa", "file.parse.completed", {"file_id": "fa"})
    assert qa.qsize() == 1
    assert qb.qsize() == 0                                   # 审查重点 4：跨项目隔离


def test_full_queue_drops_silently():
    # 审查重点 1：慢消费者满队列 → 丢弃不阻塞发布方（at-most-once）。
    # put_nowait 满丢新（保留先入队者）；错过的事件由 connected 快照 + REST 对账兜底。
    ctx = _ctx_with_buses()
    q = subscribe(ctx, "p1", maxsize=2)
    for i in range(5):
        publish(ctx, "p1", "file.parse.progress", {"i": i})
    assert q.qsize() == 2                                    # 队列未溢出、发布方未阻塞
    assert q.get_nowait()[1]["i"] == 0
    assert q.get_nowait()[1]["i"] == 1


def test_unsubscribe_stops_delivery():
    ctx = _ctx_with_buses()
    q = subscribe(ctx, "p1")
    unsubscribe(ctx, "p1", q)
    publish(ctx, "p1", "heartbeat", {})
    assert q.qsize() == 0
    unsubscribe(ctx, "p1", q)                                # 重复清理不报错


def test_subscribe_publish_concurrent_safe():
    # 同 loop 并发订阅/发布不崩（事件循环单线程假设）
    async def run():
        ctx = _ctx_with_buses()
        qs = [subscribe(ctx, "p") for _ in range(3)]
        for _ in range(10):
            publish(ctx, "p", "heartbeat", {})
        await asyncio.sleep(0)
        assert all(q.qsize() == 10 for q in qs)
    asyncio.run(run())
