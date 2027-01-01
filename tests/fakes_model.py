"""FakeModel——模型测试替身（docs/m2-design.md §16：所有模型调用零网络）。

按脚本弹 ChatResponse（AgentScope 形状：content=[TextBlock|ToolCallBlock…],
is_last）；耗尽重复末项。记录 calls 供断言。
script 项也可为 async generator（流式 chunks，M2-5）：Agent._reasoning_impl
对 asyncgen 逐块消费，非末块转 delta 事件、末块（is_last）取完整文本与
finished_reason。流式项耗尽后不回退重复（生成器不可重放）。
"""

from collections.abc import AsyncIterator

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse, FinishedReason

__all__ = ["FakeModel", "stream_script"]


def stream_script(deltas: list[str], full_text: str | None = None,
                  finished_reason: FinishedReason = FinishedReason.COMPLETED
                  ) -> AsyncIterator[ChatResponse]:
    """构造流式脚本：增量块（is_last=False）+ 完整末块（is_last=True）。"""
    async def gen() -> AsyncIterator[ChatResponse]:
        for d in deltas:
            yield ChatResponse(content=[TextBlock(type="text", text=d, id="t1")],
                               is_last=False)
        yield ChatResponse(
            content=[TextBlock(type="text", text=full_text or "".join(deltas), id="t1")],
            is_last=True, finished_reason=finished_reason)
    return gen()


class _StubFormatter:
    """Agent.reply 只读 supported_input_media_types——桩即可。"""

    def __init__(self) -> None:
        self.supported_input_media_types: list = []


class _StubTokenizer:
    async def count_tokens(self, *args, **kwargs):
        return 0


class FakeModel:
    def __init__(self, script: list[ChatResponse]) -> None:
        self._queue = list(script)
        self._last: ChatResponse | None = script[-1] if script else None
        self.formatter = _StubFormatter()
        self.count_tokens = _StubTokenizer().count_tokens
        self.max_continuations = 0
        self.context_size = 131072
        self.model = "fake-model"
        self.stream = False
        self.calls: list[dict] = []

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls.append({"messages": messages, "tools": tools})
        if self._queue:
            item = self._queue.pop(0)
            if isinstance(item, Exception):
                raise item                          # 脚本项为异常 → 该次调用抛错
            if isinstance(item, ChatResponse):
                self._last = item
            return item
        return self._last
