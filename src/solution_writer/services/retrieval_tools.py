"""检索双通道工具（docs/m2-design.md §9.1/§14，D27/D28）。

- search_ranked：通道二包装（services/search.py::search_project 薄包装）；
  每次命中的 citation 串并入白名单集合（§9.2 引用白名单校验的数据源）。
- locate_chunk：agentic 模式的确定性锚定——行号 → 字符偏移 → chunks 反查
  → 与 ranked 同构的 citation（D12 溯源不因通道而弱化）。
"""

from solution_writer.app_context import AppContext
from solution_writer.services.citation import build_citation, citation_display
from solution_writer.services.search import search_project

__all__ = ["locate_chunk", "wrap_search_ranked"]


def locate_chunk(ctx: AppContext, project_id: str, file: str, line: int) -> dict:
    """§9.1 契约：file 相对 workdir（<fid>/parsed/full.md），line 1 起行号。

    行首偏移 → project 级反查 char_start <= off < char_end 的块 → citation
    与块摘要；未命中任何块返回 {"error": "line_not_in_chunk"}。
    """

    md_path = (ctx.settings.data_dir / "projects" / project_id / "files" / file)
    if not md_path.is_file():
        return {"error": "line_not_in_chunk"}
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    if line < 1 or line > len(lines):
        return {"error": "line_not_in_chunk"}
    offset = sum(len(ln) for ln in lines[: line - 1])

    row = ctx.db.conn().execute(
        "SELECT c.*, f.category AS _category, f.original_filename AS _fname"
        " FROM chunks c JOIN source_files f ON f.id = c.source_file_id"
        " WHERE c.project_id = ? AND c.char_start <= ? AND c.char_end > ?"
        " ORDER BY c.char_start LIMIT 1",
        (project_id, offset, offset)).fetchone()
    if row is None:
        return {"error": "line_not_in_chunk"}
    r = dict(row)
    cite = build_citation(
        source_file_id=r["source_file_id"], category=r["_category"],
        original_filename=r["_fname"], heading_path=r["heading_path"],
        chunk_index=r["chunk_index"], page_numbers=r["page_numbers"])
    text_preview = r["text"][:400]
    return {"citation": citation_display(cite), "citation_fields": cite,
            "heading_path": r["heading_path"], "chunk_index": r["chunk_index"],
            "text": text_preview, "images": []}


def wrap_search_ranked(ctx: AppContext, project_id: str,
                       whitelist: set[str] | None = None):
    """返回 ranked 检索可调用（§9.1）；命中 citation 并入 whitelist（§9.2 白名单）。"""

    def search_ranked(query: str, category: str | None = None, top_k: int = 5) -> dict:
        hits = search_project(ctx.db, project_id, query, top_k=top_k, category=category)
        if whitelist is not None:
            for h in hits:
                whitelist.add(h["citation"])
        return {"hits": hits}

    return search_ranked
