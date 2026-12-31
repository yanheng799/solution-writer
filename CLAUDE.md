# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目

solution-writer — AgentScope 驱动的技术方案写作智能体（后端 FastAPI + SQLite，M1 资料摄取链路已完成）。里程碑 M1（摄取）/ M2（写作主流程）/ M3（前端+导出）见 `docs/roadmap.md`。

## 常用命令

```bash
uv sync                                    # 安装依赖（含 agentscope[tools] 的 ripgrep wheel，无需系统安装）
uv run pytest                              # 全量测试
uv run pytest tests/test_ingest.py         # 单文件
uv run pytest tests/test_ingest.py::test_x # 单测试
uv run pytest tests/test_x.py -k "关键词"   # 按名过滤
uv run ruff check src tests scripts        # lint（line-length 100, py312）
uv run solution-writer                     # 启动服务（127.0.0.1:8000；需 .env 含 MINERU_API_TOKEN）

# 检索评测（完整流程见 scripts/README_EVAL.md）
uv run python scripts/import_corpus.py --project 评测语料 <语料目录>   # 批量入库（服务需在跑）
uv run python scripts/eval_retrieval.py                                # 三指标 + jieba 决策建议
```

测试全部离线：MinerU 经 `tests/fakes.py` 的 FakeProvider 注入（`make_app(provider_factory=lambda: fake, mineru_api_token="tok", poll_base_interval=0.01)`），HTTP 层用 httpx MockTransport；conftest 的 autouse fixture 隔离 OS 环境变量（MINERU_API_TOKEN 等），显式传参可覆盖。

## 架构（跨文件约束，改动前必读）

**设计权威在 `docs/`**：`decisions.md`（D1–D27，含被推翻项）、`m1-design.md`（M1 详细设计，章节号被代码注释引用）、`roadmap.md`。改设计相关代码前先读对应章节；`docs/decisions.md` 与 `m1-design.md` 本体不由实现切片随意修改。

**分层边界（D15）**：SQL 只存在于 `repositories/` 与 `migrations/`；api 层薄（校验 + 调 service/repository）；services 层是纯函数（chunking/citation/search 组装）或编排（ingest）。事务边界也在 repository / `services/ingest_store.py`。

**并发模型（§7.3/D26）**：`db.py` 用 threading.local 每线程一连接；FastAPI 路由 `def`（线程池）+ 解析协程经 `asyncio.to_thread` 调 repository。推论：**跨 to_thread 调用可能换连接**——多语句事务必须整体放进一个同步函数经一次 `asyncio.to_thread`（见 `ingest_store.py`）；`asyncio.Lock`/`asyncio.Queue` 等只能在事件循环协程体内碰（events.publish 埋点均在协程体内）。

**解析状态机（§10.3 唯一权威）**：`source_files.parse_status` 迁移 pending→uploaded→submitted→parsing→completed/failed；`uploaded` = PUT 完成；错误码全集与 retryable 判定见 §10.4 与 `services/ingest.py` 的 `_RETRYABLE_CODES`。Provider（`parser/mineru.py`）内部产生 `MinerUError.category/retryable`（HTTP 状态码 + 业务 code/msg 关键词分类），编排层 except 链只做分发：ParseValidationError→incomplete、MinerUError→category、其他→internal_error。**业务码表官方未公开**——`CODE_CATEGORY_MAP` 仅含已核实值，复核归真 token 验收。

**SSE（§6）**：事件仅通知、状态真相在 REST；`events.py` 广播总线 at-most-once（每订阅者有界 Queue，满即丢）；`api/sse.py` 帧格式 id/event/data 逐字，connected 快照先订阅后查询。

**检索双通道（D27/§11）**：通道一 `toolkit_assembly.py`（agentscope Grep/Read/Glob 绑定项目目录，写作智能体用）；通道二 `POST /search`（`ChunkRepo.search` 内 MATCH≥3字/LIKE<3字分流 + bm25；short 类不进 top-5/top-3 分母）。citation 全链路共用 `services/citation.py`。

**迁移**：`migrations/` 顺序 SQL，`PRAGMA user_version` 记版本，每文件一事务；连接级 PRAGMA（WAL 等）在 `db.py` 事务外设置，不写进迁移文件。

## 实测行为（勿凭设计文档假设）

- **agentscope 内置 Read 工具仅接受绝对路径**（backend.isabs 校验）；Grep/Glob 支持相对路径（解析到 LocalBackend.workdir）。M2 提示词需区分。
- **httpx ASGITransport 缓冲完整响应体**——无限 SSE 流测试必挂；SSE 测试用手动 ASGI 驱动（见 `tests/test_sse_endpoint.py` 的 `_collect_frames`）。
- **TestClient 无 `with` 时每请求独立 portal**——background 里 `create_task` 会随 portal 关闭被取消；`schedule_parse` 用直接 await（BackgroundTask 在响应发送后执行，202 语义不变）。
- starlette 断开路径不会同步 aclose SSE 生成器（finally 经 GC finalizer 延迟执行）——泄漏有界，勿试图在断开回调里清理订阅。
- SQLite 的 `resp.json()`/空响应可能抛 ValueError（非 httpx.HTTPError）——捕获网络错误时一并捕 ValueError。

## 约定

- 提交信息：中文 conventional commits，附 issue 引用，如 `feat: xxx（M1-3 #6）`。
- 工作流：每 issue 一个 `yanheng799/<切片名>` 分支 + 一个 PR（base main），stacked 依赖时 base 指向依赖分支；实现遵循 TDD（先失败测试）。
- `.env` gitignored（模板 `.env.example`）；`data/` 运行期产物 gitignored。
