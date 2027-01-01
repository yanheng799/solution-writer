"""上下文预算装配（docs/m2-design.md §11.2，A6）。

纯函数（目录/参数筛选/经验块/模板字数）可独立单测；assemble_writing_context
是切片 5 流水线的装配入口。token 估算用字符数近似（中文 1 字 ≈ 1 token）。
经验召回在切片 6 交付——本模块只格式化调用方传入的条目。
"""

import re
import statistics
from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.params import ParamsRepo

__all__ = ["assemble_writing_context", "build_outline_toc", "format_experience_block",
           "format_params_block", "resolve_target_chars", "select_params",
           "template_target_chars"]

_TOC_BUDGET = 1500
_CHAPTER_NOTE_LIMIT = 300
_TOC_NOTE_LIMIT = 60
_PARAM_LIMIT = 20
_PARAM_MIN_FILL = 8
_TABLE_CAP = 3
_EXPERIENCE_BUDGET = 600
_TARGET_FALLBACK = 2000
_TARGET_CLAMP = (500, 4000)
_CONFLICT_NOTE = "（资料存在多个取值，须按本章语境选用）"


def build_outline_toc(chapters: list[dict], budget: int = _TOC_BUDGET) -> str:
    """全文大纲目录：层级缩进 title + note 截 60 字；超预算退化为纯 title。"""
    def _line(c: dict, with_note: bool) -> str:
        indent = "  " * (c["level"] - 1)
        note = c.get("outline_note", "")
        if with_note and note:
            return f"{indent}{c['title']}：{note[:_TOC_NOTE_LIMIT]}"
        return f"{indent}{c['title']}"

    full = "\n".join(_line(c, True) for c in chapters)
    if len(full) <= budget:
        return full
    return "\n".join(_line(c, False) for c in chapters)


def select_params(params: list[dict], title: str, outline_note: str,
                  limit: int = _PARAM_LIMIT, min_fill: int = _PARAM_MIN_FILL) -> list[dict]:
    """§11.2 筛选：confirmed/modified → 子串命中优先 ≤limit → 不足 min_fill
    按 occurrences 降序补足（总数仍 ≤limit）；kind=table 最多 3 条。"""
    usable = [p for p in params if p["status"] in ("confirmed", "modified")]
    text = f"{title} {outline_note}"
    hits = [p for p in usable
            if p["canonical_name"] in text or (p["value"] and p["value"] in text)]
    selected: list[dict] = []
    table_count = 0

    def _take(p: dict) -> bool:
        nonlocal table_count
        if len(selected) >= limit:
            return False
        if p["kind"] == "table":
            if table_count >= _TABLE_CAP:
                return False
            table_count += 1
        selected.append(p)
        return True

    for p in hits:
        _take(p)
    if len(selected) < min_fill:
        rest = [p for p in usable if p not in hits]
        rest.sort(key=lambda p: -p["occurrences"])
        for p in rest:
            if len(selected) >= min_fill:
                break
            _take(p)
    return selected


def format_params_block(selected: list[dict], conflict_keys: set[tuple]) -> str:
    """每条一行「名称：值 单位」；冲突组成员逐条加注（§9.4 裁决）。"""
    lines = []
    for p in selected:
        line = f"{p['canonical_name']}：{p['value']} {p['unit']}".rstrip()
        if (p["canonical_name"], p["unit"]) in conflict_keys:
            line += _CONFLICT_NOTE
        lines.append(line)
    return "\n".join(lines)


def format_experience_block(items: list[dict], budget: int = _EXPERIENCE_BUDGET) -> str:
    """短句列表，总长 ≤budget（§12.4 注入格式；召回由切片 6 提供）。"""
    lines: list[str] = []
    used = 0
    for item in items:
        line = f"- {item['content']}"
        if used + len(line) + 1 > budget:
            remaining = budget - used - 1
            if remaining > 2:
                lines.append(line[:remaining])
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def template_target_chars(md: str) -> int | None:
    """模板按 level-1 标题切章（代码围栏外），各章正文字数（去空白，不含
    标题行与代码块）取中位数，clamp [500, 4000]；切不出章返回 None。"""
    chapters: list[list[str]] = []
    current: list[str] | None = None
    in_fence = False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^# ", line):
            if current is not None:
                chapters.append(current)
            current = []
        elif current is not None:
            current.append(line)
    if current is not None:
        chapters.append(current)
    if not chapters:
        return None
    counts = [len(re.sub(r"\s", "", "\n".join(c))) for c in chapters]
    median = int(statistics.median(counts))
    lo, hi = _TARGET_CLAMP
    return max(lo, min(hi, median))


def resolve_target_chars(ctx: AppContext, project_id: str,
                         chapter: dict | None = None) -> int:
    """优先级：章节级用户值 > 显式配置 > 模板中位数 > 2000（2027-01-01 裁决）。"""
    if chapter and chapter.get("target_chars"):
        return int(chapter["target_chars"])
    if ctx.settings.chapter_target_chars is not None:
        return ctx.settings.chapter_target_chars
    files = FileRepo(ctx.db).list_by_project(project_id)
    for f in files:
        if f["category"] != "template" or f["parse_status"] != "completed":
            continue
        if not f["markdown_path"]:
            continue
        try:
            md = Path(f["markdown_path"]).read_text(encoding="utf-8")
        except OSError:
            continue
        target = template_target_chars(md)
        if target is not None:
            return target
    return _TARGET_FALLBACK


async def assemble_writing_context(ctx: AppContext, project_id: str, chapter: dict,
                                   experiences: list[dict] | None = None) -> dict:
    """切片 5 流水线装配入口：五块文本 + target_chars（填 §13.3 模板）。

    经验召回切片 6 接入；当前调用方传条目列表（默认空）。
    """
    import asyncio

    from solution_writer.services.summary import build_summaries_block

    chapters = await asyncio.to_thread(ChaptersRepo(ctx.db).list_by_project, project_id)
    params = await asyncio.to_thread(ParamsRepo(ctx.db).list_by_project, project_id)
    conflict_keys = await asyncio.to_thread(
        ParamsRepo(ctx.db).conflict_group_keys, project_id)
    selected = select_params(params, chapter["title"], chapter.get("outline_note", ""))
    summaries = await build_summaries_block(
        ctx, project_id, chapter["order_index"] - 1)
    target = await asyncio.to_thread(resolve_target_chars, ctx, project_id, chapter)
    note = chapter.get("outline_note", "")[:_CHAPTER_NOTE_LIMIT]
    return {
        "outline_toc": build_outline_toc(chapters),
        "chapter_block": f"{chapter['title']}\n{note}".rstrip(),
        "params_block": format_params_block(selected, conflict_keys),
        "summaries": summaries,
        "experience_block": format_experience_block(experiences or []),
        "target_chars": target,
    }