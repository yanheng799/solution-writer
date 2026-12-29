"""FakeProvider 行为测试（测试基建自身正确性）。"""
import asyncio

import pytest

from solution_writer.parser.base import ProviderState
from solution_writer.parser.mineru import ParseValidationError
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


def test_download_extracts_zip_to_dest(tmp_path):
    fake = FakeProvider()
    asyncio.run(fake.download("http://fake/zip", tmp_path))
    assert (tmp_path / "full.md").is_file()
    assert (tmp_path / "images" / "a.jpg").is_file()
    assert fake.download_calls == ["http://fake/zip"]


def test_download_error_passthrough(tmp_path):
    fake = FakeProvider(download_error=ParseValidationError("bad"))
    with pytest.raises(ParseValidationError):
        asyncio.run(fake.download("http://fake/zip", tmp_path))
