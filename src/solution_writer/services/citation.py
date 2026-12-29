"""citation 构造——结构化对象 + 展示串（docs/m1-design.md §8.3）。

全链路（search API、通道二 search_ranked 工具、M2 参数溯源）共用同一构造。
"""

CATEGORY_CN = {"project_material": "项目资料", "template": "模板", "exemplar": "优秀样例"}

__all__ = ["CATEGORY_CN", "build_citation", "citation_display"]


def build_citation(*, source_file_id: str, category: str, original_filename: str,
                   heading_path: str, chunk_index: int, page_numbers: str) -> dict:
    """§8.3 结构化 citation 对象（M2 参数溯源直接入库的出处结构）。"""
    return {"source_file_id": source_file_id, "category": category,
            "original_filename": original_filename, "heading_path": heading_path,
            "chunk_index": chunk_index, "page_numbers": page_numbers}


def citation_display(c: dict) -> str:
    """§8.3 展示串：面向 LLM 提示词与前端直接渲染。"""
    return (f"[来源: {CATEGORY_CN.get(c['category'], c['category'])}/"
            f"{c['original_filename']} > {c['heading_path']} > #{c['chunk_index']}]")
