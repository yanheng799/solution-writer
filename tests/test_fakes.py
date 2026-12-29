"""FakeProvider 行为测试（测试基建自身正确性）。"""
import asyncio

from solution_writer.parser.base import ProviderState
from tests.fakes import FakeProvider


def test_submit_returns_incrementing_ids():
    fake = FakeProvider()
    id1 = asyncio.run(fake.submit(None, "a.pdf", {}))
    id2 = asyncio.run(fake.submit(None, "b.pdf", {}))
    assert id1 == "fake-1" and id2 == "fake-2"
    assert fake.submit_calls == ["a.pdf", "b.pdf"]


def test_poll_follows_script_then_repeats_last():
    fake = FakeProvider(poll_states=[(ProviderState.RUNNING, "running"),
                                     (ProviderState.DONE, "done")])
    tid = asyncio.run(fake.submit(None, "a.pdf", {}))
    r1 = asyncio.run(fake.poll(tid))
    assert r1.state is ProviderState.RUNNING and r1.detail_state == "running"
    r2 = asyncio.run(fake.poll(tid))
    assert r2.state is ProviderState.DONE and r2.zip_url == "http://fake/zip"
    r3 = asyncio.run(fake.poll(tid))  # 队列耗尽重复末项（超时测试依赖）
    assert r3.state is ProviderState.DONE
