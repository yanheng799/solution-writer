"""检索编排——hit 组装（docs/m1-design.md §5.3/§9.2）。

查询分流 SQL 在 ChunkRepo.search（§9.1）；本层组装 citation（复用 §8.3
构造函数，全链路共用）与关联图片（images.chunk_id，裁决 3.2）。
"""

from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.images import ImageRepo
from solution_writer.services.citation import build_citation, citation_display

__all__ = ["search_project"]


def search_project(db, project_id: str, query: str, top_k: int = 5,
                   category: str | None = None) -> list[dict]:
    """§5.3 hit 结构：citation 展示串 + 结构化字段 + 关联图片元数据。"""
    rows = ChunkRepo(db).search(project_id, query, top_k=top_k, category=category)
    if not rows:
        return []
    images_by_chunk = ImageRepo(db).list_by_chunk_ids([r["id"] for r in rows])
    hits: list[dict] = []
    for r in rows:
        cite = build_citation(
            source_file_id=r["source_file_id"], category=r["category"],
            original_filename=r["original_filename"], heading_path=r["heading_path"],
            chunk_index=r["chunk_index"], page_numbers=r["page_numbers"],
        )
        hits.append({
            "source_file_id": r["source_file_id"],
            "category": r["category"],
            "original_filename": r["original_filename"],
            "heading_path": r["heading_path"],
            "chunk_index": r["chunk_index"],
            "page_numbers": r["page_numbers"],
            "citation": citation_display(cite),
            "text": r["text"],
            "score": r["score"],
            "images": images_by_chunk.get(r["id"], []),
        })
    return hits
