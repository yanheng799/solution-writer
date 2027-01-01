"""大纲服务（docs/m2-design.md §10）。

本文件前半为纯函数（解析器 §10.1 / 模板骨架 §10.2），可独立单测；
生成编排与确认事务在后半（任务 2/3 追加）。
"""

import re

__all__ = ["OutlineParseError", "extract_template_outline", "parse_outline_md"]

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_DEEP_HEADING_RE = re.compile(r"^#{5,}\s*")
_FENCE_RE = re.compile(r"^(```|~~~)")

_MAX_TEMPLATE_HEADINGS = 40


class OutlineParseError(Exception):
    """§10.1 解析失败；code ∈ {outline_empty, outline_parse_failed}（api 层转 422）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_outline_md(content_md: str) -> list[dict]:
    """§10.1 逐字：→ [{"title", "level", "note"}]（顺序即 order_index 序）。

    - `#`–`####` 成章节（level 1–4）；`#####`+ 并入当前章 note（不新增层级）；
    - 章节 note = 标题行下非标题文本（多段换行连接，去首尾空白）；
    - ``` / ~~~ 围栏内的 `#` 行不算标题（原样并入 note）；
    - 首个标题前的文本丢弃；content_md 空 → outline_empty；
      无任何标题 → outline_parse_failed。
    """
    if not content_md.strip():
        raise OutlineParseError("outline_empty", "大纲为空")

    sections: list[dict] = []
    cur_lines: list[str] | None = None          # None = 尚未遇到首个标题
    in_fence = False
    fence_mark = ""

    for raw in content_md.splitlines():
        stripped = raw.strip()
        fence = _FENCE_RE.match(stripped)
        if fence:
            mark = fence.group(1)
            if not in_fence:
                in_fence, fence_mark = True, mark
            elif mark == fence_mark:
                in_fence, fence_mark = False, ""
            if cur_lines is not None:
                cur_lines.append(raw)
            continue
        m = None if in_fence else _HEADING_RE.match(stripped)
        if m:
            cur_lines = []                       # 开新节（前一节已收束）
            sections.append({"title": m.group(2), "level": len(m.group(1)),
                             "note": ""})
            sections[-1]["_lines"] = cur_lines   # type: ignore[typeddict-item]
        elif cur_lines is not None:
            cur_lines.append(raw)                # ##### 深层/正文/围栏均并入当前节

    if not sections:
        raise OutlineParseError("outline_parse_failed", "大纲中无任何 # 标题")

    for sec in sections:
        lines = sec.pop("_lines")
        # 段落化：按空行分组，每段 strip，非空段以换行连接，整体 strip
        paragraphs: list[str] = []
        buf: list[str] = []
        for ln in lines:
            if ln.strip():
                buf.append(ln.strip())
            elif buf:
                paragraphs.append("\n".join(buf))
                buf = []
        if buf:
            paragraphs.append("\n".join(buf))
        sec["note"] = "\n".join(paragraphs)
    return sections


def extract_template_outline(md_text: str,
                             max_headings: int = _MAX_TEMPLATE_HEADINGS) -> str:
    """模板结构骨架（§10.2）：标题行按层级缩进（level-1 个两空格）+ title。

    ≤max_headings 行；围栏内 # 跳过（与解析器同规则）。
    """
    out: list[str] = []
    in_fence = False
    fence_mark = ""
    for raw in md_text.splitlines():
        stripped = raw.strip()
        fence = _FENCE_RE.match(stripped)
        if fence:
            mark = fence.group(1)
            if not in_fence:
                in_fence, fence_mark = True, mark
            elif mark == fence_mark:
                in_fence, fence_mark = False, ""
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(stripped)
        if m:
            level = len(m.group(1))
            out.append("  " * (level - 1) + m.group(2))
            if len(out) >= max_headings:
                break
    return "\n".join(out)
