"""FakeModel——模型测试替身（docs/m2-design.md §16：所有模型调用零网络）。

按脚本弹 ChatResponse（AgentScope 形状：content=[TextBlock|ToolCallBlock…],
is_last）；耗尽重复末项。记录 calls 供断言。
"""

from agentscope.model._model_response import ChatResponse

__all__ = ["FakeModel"]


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
            self._last = self._queue.pop(0)
        return self._last
