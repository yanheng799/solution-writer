# solution-writer

技术方案写作智能体 — AgentScope 驱动的分阶段人机协作方案写作系统。

## 当前状态

**M1（资料摄取链路）已完成并验收**：项目/文件 CRUD、MinerU 解析编排与状态机（含兜底分类、提交重试、启动对账、reparse）、切块与 FTS5 ranked 检索、SSE 事件流、Toolkit 文件工具装配、检索评测脚手架。`uv run pytest` 190 passed，`uv run ruff check .` 通过。

FTS5 trigram 中文检索已在 4 份真实文档（613 块）上实测达标（top-5 100% / top-3 95% / 短词 100%），**不迁移 jieba**，记录见 [scripts/README_EVAL.md](scripts/README_EVAL.md)。

**M2（参数确认 / 大纲 / 逐章写作 / 评审 / 经验库）与 M3（前端 + docx 导出）尚未开工**，`frontend/` 仍为占位。

决策与设计文档是权威来源（README 不重复维护决策表）：

- [docs/decisions.md](docs/decisions.md) — 决策记录（27 条，含被推翻/被修订项及理由）
- [docs/workflow.md](docs/workflow.md) — 方案写作全流程（阶段行为约定、前端布局、数据存放）
- [docs/roadmap.md](docs/roadmap.md) — 里程碑 M1/M2/M3 与详细设计待定清单
- [docs/m1-design.md](docs/m1-design.md) — M1 详细设计（API/SSE/表结构/切块/MinerU 集成）

一句话概览：AgentScope 2.x + DashScope 驱动的三角色写作流水线（大纲 → 章节写作 → 评审），MinerU 精准解析摄取资料，SQLite FTS5 关键词检索，参数前置确认，用户历史方案作模板（结构 + 风格参考），自研经验条目库沉淀写作经验；React 18 + AntD 左右两栏自研前端，SSE 流式；uv 管理，Python ≥ 3.11。

## 开发环境

```bash
# 同步依赖（uv 自动接管/重建 .venv）
uv sync

# 运行测试
uv run pytest

# 代码检查
uv run ruff check .
```

## 解析与事件流（curl 演示）

```bash
# 1. 配置 token 并启动
cp .env.example .env   # 填入 MINERU_API_TOKEN
uv run solution-writer

# 2. 终端 A：订阅项目事件流（connected 快照 + 实时事件 + 15s 心跳）
curl -N http://127.0.0.1:8000/api/projects/<PID>/events

# 3. 终端 B：创建项目并上传（解析自动触发，终端 A 实时可见状态迁移）
curl -s -X POST http://127.0.0.1:8000/api/projects -H 'Content-Type: application/json' -d '{"name": "演示项目"}'
curl -s -X POST http://127.0.0.1:8000/api/projects/<PID>/files   -F 'file=@需求书.pdf' -F 'category=project_material'

# 4. 检索验证（M1-3）
curl -s -X POST http://127.0.0.1:8000/api/projects/<PID>/search   -H 'Content-Type: application/json' -d '{"query": "核心交换机", "top_k": 5}'
```

## 目录结构

```
solution-writer/
├── pyproject.toml          # uv 管理的 Python 工程定义
├── docs/                   # 决策记录、写作流程、路线图
├── src/solution_writer/    # Python 后端包（FastAPI + AgentScope 编排）
├── tests/                  # 后端测试
├── frontend/               # React 18 + Vite + Ant Design 前端（待脚手架）
└── data/                   # SQLite 数据库与解析产物（gitignored）
```
