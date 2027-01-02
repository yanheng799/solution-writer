"""SSE 事件契约测试（D47）：每切片验收门。

后端 broadcast、前端订阅、mock 仿真三方必须同源：
- publish() 调用点扫描 == EMITTED_EVENTS 权威清单（双向，防漏登记/防死常量）；
- client.ts names == EMITTED_EVENTS ∪ {connected}（等值而非包含，顺带清除死订阅）；
- mock.ts emit ⊆ EMITTED_EVENTS（mock 不得发明真后端不存在的事件名）。
任何一项漂移本文件直接红。
"""

import re
from pathlib import Path

from solution_writer.event_names import EMITTED_EVENTS, TRANSPORT_EVENTS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "solution_writer"
FRONT = ROOT / "frontend" / "src"


def _emitted_by_backend() -> set[str]:
    names: set[str] = set()
    for py in [* (SRC / "api").glob("*.py"), *(SRC / "services").rglob("*.py")]:
        names |= set(re.findall(
            r'publish\(\s*\w+\s*,\s*[^,]+,\s*"([a-z][a-z_.]*)"',
            py.read_text(encoding="utf-8")))
    return names


def _client_subscribed() -> set[str]:
    src = (FRONT / "api" / "client.ts").read_text(encoding="utf-8")
    block = re.search(r"const names = \[(.*?)\]", src, re.DOTALL)
    assert block, "client.ts 未找到 subscribe names 数组"
    return set(re.findall(r"'([^']+)'", block.group(1)))


def _mock_emitted() -> set[str]:
    src = (FRONT / "api" / "mock.ts").read_text(encoding="utf-8")
    return set(re.findall(r"emit\(\s*\w+,\s*'([^']+)'", src))


def test_backend_broadcasts_match_canonical_list():
    assert _emitted_by_backend() == set(EMITTED_EVENTS)


def test_sse_frames_transport_names():
    src = (SRC / "api" / "sse.py").read_text(encoding="utf-8")
    framed = set(re.findall(r'_frame\("([a-z_.]+)"', src))
    assert framed == set(TRANSPORT_EVENTS)


def test_frontend_subscribes_every_broadcast_no_dead():
    assert _client_subscribed() == set(EMITTED_EVENTS) | {"connected"}


def test_mock_only_emits_real_contract_events():
    assert _mock_emitted() <= set(EMITTED_EVENTS)


def test_workspace_dispatch_cases_are_known_events():
    src = (FRONT / "hooks" / "useWorkspace.ts").read_text(encoding="utf-8")
    cases = set(re.findall(r"case '([^']+)':", src))
    assert cases <= set(EMITTED_EVENTS) | TRANSPORT_EVENTS
