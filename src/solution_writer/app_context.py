"""应用上下文——跨层依赖的显式组合根（替代 app.state 服务定位器）。

所有跨层消费方（services 编排、events 总线、api 端点）收 `ctx: AppContext`，
依赖图在构造处（main.create_app）一目了然；新增依赖 = 加一个带类型的字段 +
组合根一处赋值，不再是 app.state 的无类型槽位。
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from solution_writer.config import Settings
from solution_writer.db import Database
from solution_writer.parser.base import ParserProvider

__all__ = ["AppContext"]


@dataclass
class AppContext:
    db: Database
    settings: Settings
    #: 每次解析创建一个 Provider 实例（测试注入 FakeProvider 的 seam）
    parser_provider_factory: Callable[[], ParserProvider]
    #: 模型工厂（M2：purpose → ChatModel；测试注入 FakeModel）
    model_factory: Callable[[str], object]
    #: 项目级解析互斥锁（D26；事件循环单线程内 get-or-create）
    project_locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    #: SSE 事件总线（§6.3：项目 → {queue_id: Queue}）
    event_buses: dict[str, dict[int, asyncio.Queue]] = field(default_factory=dict)
