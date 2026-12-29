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
    绝对路径语义见模块 docstring 的作用域说明。rg（ripgrep）经
    agentscope[tools] 依赖带入，开箱可用。
    """
    backend = LocalBackend(workdir=str(project_files_dir))
    tk = Toolkit()
    await tk.add_tool([Grep(backend=backend), Read(backend=backend),
                       Glob(backend=backend)])
    return tk
