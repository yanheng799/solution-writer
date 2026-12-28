# solution-writer

技术方案写作智能体 — AgentScope 驱动的分阶段人机协作方案写作系统。

## 当前状态

开发环境已就绪。两轮需求拷问已完成，决策记录在 `docs/`（权威来源，README 不再重复维护决策表）：

- [docs/decisions.md](docs/decisions.md) — 决策记录（23 条，含被推翻/被修订项及理由）
- [docs/workflow.md](docs/workflow.md) — 方案写作全流程（阶段行为约定、前端布局、数据存放）
- [docs/roadmap.md](docs/roadmap.md) — 里程碑 M1/M2/M3 与详细设计待定清单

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
