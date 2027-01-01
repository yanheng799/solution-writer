"""document 汇总（docs/m2-design.md §6.3；裁决 9）。

纯拼接：各章 content_md 按 order_index（调用方传入已排序行）用空行连接，
不加额外标题——章正文已含自身标题层级；封面/目录等元信息属 M3 导出。
"""

__all__ = ["assemble_document"]


def assemble_document(rows: list[dict]) -> str:
    return "\n\n".join(r["content_md"] for r in rows)