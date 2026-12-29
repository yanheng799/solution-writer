"""智能体工具装配——通道一（docs/m1-design.md §11.1，D27）。

作用域说明（§11.1 源码核实）：LocalBackend 对模型传入的绝对路径不做强制
重定向；越界防护依赖 D26 单用户本地假设；v2 多用户部署时在此加工具中间件
限制路径。每项目一个 Toolkit，模型天然只见本项目文件（workdir 闭包绑定）。

**实测偏离（agentscope 2.0.13，M2 提示词必须区分）**：
- Grep/Glob：支持相对路径，解析到 workdir（path="." 即项目目录）；
- Read：**仅接受绝对路径**（backend.isabs 校验，相对路径直接返回
  ERROR chunk）——§11.1「提示词约定使用相对路径」对 Read 不成立，
  M2 提示词需让模型用绝对路径调 Read、相对路径调 Grep/Glob。
"""

from pathlib import Path

from agentscope.tool import Glob, Grep, LocalBackend, Read, Toolkit

__all__ = ["build_project_toolkit"]


async def build_project_toolkit(project_files_dir: Path) -> Toolkit:
    """绑定项目文件目录的文件工具集（Grep/Read/Glob，§11.1）。

    相对路径在 Grep/Glob 内解析到 project_files_dir（LocalBackend workdir）；
    Read 仅接受绝对路径（见模块 docstring 实测偏离）。rg（ripgrep）经
    agentscope[tools] 依赖带入，开箱可用。前置条件：project_files_dir
    已存在（调用方保证；LocalBackend 不校验，错误延迟到工具调用才暴露）。
    """
    backend = LocalBackend(workdir=str(project_files_dir))
    tk = Toolkit()
    await tk.add_tool([Grep(backend=backend), Read(backend=backend),
                       Glob(backend=backend)])
    return tk
