"""检索双通道工具（docs/m2-design.md §9.1/§14，D27/D28）。

- search_ranked：通道二包装（services/search.py::search_project 薄包装）；
  每次命中的 citation 串并入白名单集合（§9.2 引用白名单校验的数据源）。
- locate_chunk：agentic 模式的确定性锚定——行号 → 字符偏移 → chunks 反查
  → 与 ranked 同构的 citation（D12 溯源不因通道而弱化）。
"""

from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.images import ImageRepo
from solution_writer.services.citation import build_citation, citation_display
from solution_writer.services.search import search_project

__all__ = ["locate_chunk", "wrap_locate_chunk", "wrap_search_ranked"]


def locate_chunk(ctx: AppContext, project_id: str, file: str, line: int) -> dict:
    """§9.1 契约：file 相对 workdir（<fid>/parsed/full.md），line 1 起行号。

    审查修复 I4：char_start/char_end 是**每文件内**偏移——file 首段即 fid，
    反查必须按 source_file_id 过滤（多文件项目下项目级反查会命中错误文件）。
    SQL 经 ChunkRepo.find_by_offset（D15）；未命中返回 line_not_in_chunk。
    """
    fid = file.split("/", 1)[0]
    src = FileRepo(ctx.db).get(fid)
    if src is None or src["project_id"] != project_id:
        return {"error": "line_not_in_chunk"}
    md_path = Path(ctx.settings.data_dir) / "projects" / project_id / "files" / file
    if not md_path.is_file():
        return {"error": "line_not_in_chunk"}
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if line < 1 or line > len(lines):
        return {"error": "line_not_in_chunk"}
    offset = sum(len(ln) for ln in lines[: line - 1])

    chunk = ChunkRepo(ctx.db).find_by_offset(project_id, fid, offset)
    if chunk is None:
        return {"error": "line_not_in_chunk"}
    cite = build_citation(
        source_file_id=fid, category=src["category"],
        original_filename=src["original_filename"],
        heading_path=chunk["heading_path"], chunk_index=chunk["chunk_index"],
        page_numbers=chunk["page_numbers"])
    images = ImageRepo(ctx.db).list_by_chunk_ids([chunk["id"]]).get(chunk["id"], [])
    return {"citation": citation_display(cite), "citation_fields": cite,
            "heading_path": chunk["heading_path"],
            "chunk_index": chunk["chunk_index"],
            "text": chunk["text"][:400], "images": images}


def wrap_locate_chunk(ctx: AppContext, project_id: str,
                      whitelist: dict[str, dict] | None = None):
    """返回 locate_chunk 可调用；命中 citation 并入白名单（裁决 2，§9.1/D12：
    agentic 通道引用与 ranked 同构，白名单值 = citation_fields + 展示串）。"""

    def locate(file: str, line: int) -> dict:
        result = locate_chunk(ctx, project_id, file, line)
        if whitelist is not None and "citation" in result:
            whitelist[result["citation"]] = {**result["citation_fields"],
                                             "citation": result["citation"]}
        return result

    return locate


def wrap_search_ranked(ctx: AppContext, project_id: str,
                       whitelist: dict[str, dict] | None = None):
    """返回 ranked 检索可调用（§9.1）。

    命中 citation 并入 whitelist（§9.2 白名单；审查修复 I5：dict 存
    citation 串 → hit 结构，抽取入库时可落结构化引用而非仅展示串）。
    """

    def search_ranked(query: str, category: str | None = None, top_k: int = 5) -> dict:
        hits = search_project(ctx.db, project_id, query, top_k=top_k, category=category)
        if whitelist is not None:
            for h in hits:
                whitelist[h["citation"]] = h
        return {"hits": hits}

    return search_ranked
