# M1-4 Toolkit 文件工具装配 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 实现写作/评审智能体（M2 消费）的文件工具装配（issue #7）：`build_project_toolkit(项目文件目录)` → Toolkit + LocalBackend + Grep/Read/Glob，并在真实 agentscope API 上完成中文命中验收。

**架构：** 单函数装配（§11.1 逐字形状）；测试经 `toolkit.get_tool("Grep")` 等拿实例直接 `await tool.call(...)`（手动 ASGI 无关——纯函数级）。已实测 agentscope 2.0.13 API：`add_tool`/`get_tool_schemas`/`get_tool` **均为协程**；工具注册名首字母大写（`"Grep"/"Read"/"Glob"`）；`ToolChunk.content[0]["text"]` 承载输出；`LocalBackend(workdir=…)` 使工具内相对路径解析到项目目录。

**技术栈：** agentscope[tools]~=2.0.13（M1-1 已带入 ripgrep wheel）/ pytest

**规格：** docs/m1-design.md §11.1（权威，代码块逐字）+ issue #7 验收三条。执行者两份都读。

**前置事实：** main = 1c8a557。`agentscope[tools]` 依赖已在 pyproject（M1-1）。rg 经依赖带入（`_run_ripgrep` 开箱可用，无需系统安装）。本分支 `yanheng799/m1-4-toolkit-assembly`。

## 全局约束

- 装配形状逐字（§11.1）：`LocalBackend(workdir=str(项目文件目录))` + `Toolkit()` + `await tk.add_tool([Grep(backend=…), Read(backend=…), Glob(backend=…)])`；函数签名 `async def build_project_toolkit(project_files_dir: Path) -> Toolkit`。
- 作用域说明进 docstring（§11.1 逐字要点）：LocalBackend 对模型传入绝对路径不做强制重定向；越界防护依赖 D26 单用户本地假设 + M2 提示词约定相对路径；v2 多用户加工具中间件。
- 不挂 Bash/PowerShell 工具（§11.1 被否项②）；不写自定义 search 工具（被否项①）。
- 提交信息中文 conventional commits，带（M1-4 #7）。

## 审查重点（Review Focus）

1. **中文两字词 Grep 命中**（rg 子串匹配无 trigram 3 字符限制——通道一存在理由）→ 「带宽」在 content 模式命中正文（任务 1）。
2. **workdir 逃逸不可达文件不误报**：相对路径绑定后，跨项目文件不可经相对路径访问；绝对路径可达是**已知设计语义**（docstring 声明，不算 bug）（任务 1 断言相对路径行为即可）。
3. **空目录/无匹配**：Grep 无匹配返回空 content 而非异常；Glob 空目录不崩（任务 1）。
4. **多项目隔离**：两个 toolkit 绑定不同 workdir，A 的相对路径查询看不到 B 的文件（任务 1）。

---

### 任务 1：toolkit_assembly 装配与命中验收

**文件：**
- 创建：`src/solution_writer/toolkit_assembly.py`
- 测试：`tests/test_toolkit_assembly.py`

- [ ] **步骤 1：编写失败测试 `tests/test_toolkit_assembly.py`**

```python
"""Toolkit 文件工具装配测试（docs/m1-design.md §11.1；issue #7 验收）。"""
import asyncio

import pytest

from solution_writer.toolkit_assembly import build_project_toolkit

MD = "# 需求书\n\n出口带宽不低于 10Gbps，满足业务增长需求。\n\n" \
     "核心交换机选用 S12700E 系列。\n"


@pytest.fixture()
def project_dir(tmp_path):
    d = tmp_path / "projects" / "p1" / "files" / "f1"
    d.mkdir(parents=True)
    (d / "需求书.md").write_text(MD, encoding="utf-8")
    (d / "other.txt").write_text("纯文本占位。\n", encoding="utf-8")
    return d


def _text(chunk) -> str:
    return "".join(
        item.get("text", "") for item in chunk.content if isinstance(item, dict)
    )


def test_registers_three_tools(project_dir):
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        schemas = await tk.get_tool_schemas()
        names = {s.get("function", {}).get("name") or s.get("name") for s in schemas}
        assert {"Grep", "Read", "Glob"} <= names
    asyncio.run(scenario())


def test_grep_two_char_chinese_word_hits(project_dir):
    # 验收 1：rg 子串匹配无 trigram 3 字符限制——两字词「带宽」直接命中
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        grep = await tk.get_tool("Grep")
        chunk = await grep.call(pattern="带宽", path=".", output_mode="content")
        text = _text(chunk)
        assert "带宽" in text and "10Gbps" in text
    asyncio.run(scenario())


def test_grep_regex_multi_word_hits(project_dir):
    # 验收 1：正则多词命中（如 S12700E 与 系列 同行）
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        grep = await tk.get_tool("Grep")
        chunk = await grep.call(pattern=r"S12700E.*系列", path=".",
                                output_mode="content")
        assert "S12700E" in _text(chunk)
    asyncio.run(scenario())


def test_read_returns_content_via_relative_path(project_dir):
    # 验收 1+2：Read 相对路径解析到 workdir，中文内容完整
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        read = await tk.get_tool("Read")
        chunk = await read.call(file_path="需求书.md")
        text = _text(chunk)
        assert "出口带宽" in text and "S12700E" in text
    asyncio.run(scenario())


def test_glob_lists_project_files(project_dir):
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        glob = await tk.get_tool("Glob")
        chunk = await glob.call(pattern="**/*.md")
        assert "需求书.md" in _text(chunk)
    asyncio.run(scenario())


def test_projects_are_isolated_by_workdir(tmp_path):
    # 审查重点 4：A 项目相对路径查询看不到 B 项目文件
    a = tmp_path / "pa" / "files"; a.mkdir(parents=True)
    b = tmp_path / "pb" / "files"; b.mkdir(parents=True)
    (a / "secret.md").write_text("带宽秘密内容。\n", encoding="utf-8")

    async def scenario():
        tk_b = await build_project_toolkit(b)
        grep_b = await tk_b.get_tool("Grep")
        chunk = await grep_b.call(pattern="带宽", path=".", output_mode="content")
        assert "带宽" not in _text(chunk)                       # B 的 workdir 无此文件
    asyncio.run(scenario())


def test_grep_no_match_empty_not_error(project_dir):
    # 审查重点 3：无匹配返回空 content 而非异常
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        grep = await tk.get_tool("Grep")
        chunk = await grep.call(pattern="不存在的词组xyz", path=".",
                                output_mode="content")
        assert "不存在的词组xyz" not in _text(chunk)
    asyncio.run(scenario())


def test_empty_dir_glob_and_grep_ok(tmp_path):
    # 审查重点 3：空目录不崩
    empty = tmp_path / "empty"; empty.mkdir()

    async def scenario():
        tk = await build_project_toolkit(empty)
        glob = await tk.get_tool("Glob")
        grep = await tk.get_tool("Grep")
        await glob.call(pattern="**/*")
        await grep.call(pattern="任意", path=".")
    asyncio.run(scenario())
```

（`_text` 的 content 形状已实测：`chunk.content` 为 list[dict]，text 键承载输出；若实际形状有出入，实现者以真实 ToolChunk 为准调整 `_text`，断言语义不变。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_toolkit_assembly.py -q`
预期：FAIL（`toolkit_assembly` 模块不存在）

- [ ] **步骤 3：实现 `src/solution_writer/toolkit_assembly.py`**

```python
"""智能体工具装配——通道一（docs/m1-design.md §11.1，D27）。

作用域说明（§11.1 源码核实）：LocalBackend 对模型传入的绝对路径不做强制
重定向；越界防护依赖 D26 单用户本地假设 + M2 提示词约定使用相对路径；
v2 多用户部署时在此加工具中间件限制路径。每项目一个 Toolkit，模型天然
只见本项目文件（workdir 闭包绑定）。
"""

from pathlib import Path

from agentscope.tool import Glob, Grep, LocalBackend, Read, Toolkit

__all__ = ["build_project_toolkit"]


async def build_project_toolkit(project_files_dir: Path) -> Toolkit:
    """绑定项目文件目录的文件工具集（Grep/Read/Glob，§11.1）。

    相对路径在工具内解析到 project_files_dir（LocalBackend workdir）；
    绝对路径语义见模块 docstring 的作用域说明。
    """
    backend = LocalBackend(workdir=str(project_files_dir))
    tk = Toolkit()
    await tk.add_tool([Grep(backend=backend), Read(backend=backend),
                       Glob(backend=backend)])
    return tk
```

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_toolkit_assembly.py -q`
预期：8 passed

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: build_project_toolkit——Grep/Read/Glob 装配（M1-4 #7）"
```

---

### 任务 2：收尾（全量回归）

- [ ] **步骤 1：全量验证**

```bash
uv run pytest -q && uv run ruff check src tests scripts
```

预期：全绿、lint 干净（验收 3「uv sync 后开箱可用」由命中测试隐含证明——rg 来自依赖带入的 wheel，无系统安装）。

- [ ] **步骤 2：Commit（如有 lint 修正）**

```bash
git add -A && git commit -m "style: lint（M1-4 #7）" || true
```

---

## 自检记录

- **规格覆盖度**：§11.1 装配形状（任务 1 实现）、作用域 docstring（模块级 + 函数级）、依赖（前置事实：M1-1 已带）。issue 验收 1（Grep 两字词/正则多词/Read 测试）、2（相对路径 workdir 绑定）、3（命中即证明 rg 开箱可用）。✓
- **步骤扫描**：装配函数体逐字（§11.1 代码块）；测试断言以实测 API 形状（get_tool 协程、ToolChunk.content 形状）给出。✓
- **类型一致性**：`build_project_toolkit(project_files_dir: Path) -> Toolkit`（任务 1 定义与消费）。✓
- **审查重点**：四条钉在任务 1（两字词命中、相对路径隔离语义、无匹配/空目录）。✓
- **比例**：规格 §11.1 为短节，计划以测试为主体。✓
