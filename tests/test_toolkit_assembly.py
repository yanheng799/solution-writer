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
    parts = []
    for item in chunk.content:
        if isinstance(item, dict):
            parts.append(item.get("text", ""))
        else:
            parts.append(getattr(item, "text", ""))
    return "".join(parts)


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
    # 验收 1：正则多词命中（S12700E 与 系列 同行）
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        grep = await tk.get_tool("Grep")
        chunk = await grep.call(pattern=r"S12700E.*系列", path=".",
                                output_mode="content")
        assert "S12700E" in _text(chunk)
    asyncio.run(scenario())


def test_read_returns_content_via_backend_path(project_dir):
    # 验收 1：Read 经 LocalBackend 读取，中文内容完整。
    # 注意：agentscope 内置 Read 要求绝对路径（实测；与 §11.1「相对路径约定」
    # 假设不符——语义偏离已在 toolkit_assembly docstring 声明，M2 提示词需用
    # 绝对路径调 Read）。workdir 相对路径绑定由 Grep 的 path="." 证明。
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        read = await tk.get_tool("Read")
        chunk = await read.call(file_path=str(project_dir / "需求书.md"))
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
    a = tmp_path / "pa" / "files"
    a.mkdir(parents=True)
    (a / "secret.md").write_text("带宽秘密内容。\n", encoding="utf-8")
    b = tmp_path / "pb" / "files"
    b.mkdir(parents=True)

    async def scenario():
        tk_b = await build_project_toolkit(b)
        grep_b = await tk_b.get_tool("Grep")
        chunk = await grep_b.call(pattern="带宽", path=".", output_mode="content")
        # rg 无匹配时提示文本会回显模式串——断言无命中文件路径（B 项目无 secret.md）
        assert "secret.md" not in _text(chunk)
    asyncio.run(scenario())


def test_grep_no_match_empty_not_error(project_dir):
    # 审查重点 3：无匹配返回空 content 而非异常
    async def scenario():
        tk = await build_project_toolkit(project_dir)
        grep = await tk.get_tool("Grep")
        chunk = await grep.call(pattern="不存在的词组xyz", path=".",
                                output_mode="content")
        assert "需求书" not in _text(chunk)                     # 无命中文件（提示文本回显模式串属正常）
    asyncio.run(scenario())


def test_empty_dir_glob_and_grep_ok(tmp_path):
    # 审查重点 3：空目录不崩
    empty = tmp_path / "empty"
    empty.mkdir()

    async def scenario():
        tk = await build_project_toolkit(empty)
        glob = await tk.get_tool("Glob")
        grep = await tk.get_tool("Grep")
        await glob.call(pattern="**/*")
        await grep.call(pattern="任意", path=".")
    asyncio.run(scenario())
