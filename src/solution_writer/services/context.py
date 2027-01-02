"""上下文预算装配（docs/m2-design.md §11.2，A6）。

纯函数（目录/参数筛选/经验块/模板字数）可独立单测；assemble_writing_context
是切片 5 流水线的装配入口。token 估算用字符数近似（中文 1 字 ≈ 1 token）。
经验召回（切片 6）：experiences=None 时按 §12.4 召回 preference+structure。
"""

import logging
import re
import statistics
from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.services.skills import (
    DEFAULT_TEMPLATE_ROOT,
    SkillStore,
    outline_sections,
    render_skill_block,
)

__all__ = ["assemble_writing_context", "build_outline_toc", "build_skill_block",
           "format_experience_block", "format_params_block", "outline_sections",
           "resolve_target_chars", "select_params", "template_target_chars"]

logger = logging.getLogger(__name__)

_SKILL_BUDGET = 2000

_TOC_BUDGET = 1500
_CHAPTER_NOTE_LIMIT = 300
_TOC_NOTE_LIMIT = 60
_PARAM_LIMIT = 20
_PARAM_MIN_FILL = 8
_PARAM_BUDGET = 1500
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


def format_params_block(selected: list[dict], conflict_keys: set[tuple],
                        budget: int = _PARAM_BUDGET) -> str:
    """每条一行「名称：值 单位」，总长 ≤budget（§11.2 参数块 1.5k，审查发现 4）；
    冲突组成员逐条加注（§9.4 裁决）。至少保留首条，保证参数块非空。"""
    lines: list[str] = []
    used = 0
    for p in selected:
        line = f"{p['canonical_name']}：{p['value']} {p['unit']}".rstrip()
        if (p["canonical_name"], p["unit"]) in conflict_keys:
            line += _CONFLICT_NOTE
        cost = len(line) + 1
        if lines and used + cost > budget:
            break
        lines.append(line)
        used += cost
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


def _heading_level(line: str) -> int | None:
    """ATX 标题层级（1–6）；非标题返回 None。"""
    match = re.match(r"^(#{1,6})\s", line)
    return len(match.group(1)) if match else None


def template_target_chars(md: str) -> int | None:
    """模板按实际章节层级切章，各章正文字数取中位数并 clamp [500, 4000]。

    章节边界取「出现次数最多的标题层级」（同票取更浅层级，审查发现 2）：
    只按 1 级标题切分会把「# 文档名 + ## 章节」这类常见模板算成单章，中位数
    退化为全文字数并顶到上限。标题行与代码块均不计入正文字数；切不出章返回 None。
    """
    lines = md.splitlines()
    headings: list[int] = []
    in_fence = False
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        level = _heading_level(line)
        if level is not None:
            headings.append(level)
    if not headings:
        return None
    boundary = max(set(headings), key=lambda lv: (headings.count(lv), -lv))

    chapters: list[list[str]] = []
    current: list[str] | None = None
    in_fence = False
    for line in lines:
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        level = _heading_level(line)
        if level is not None:
            if level == boundary:
                if current is not None:
                    chapters.append(current)
                current = []
            continue                      # 任何标题行都不计入正文字数
        if current is not None:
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


def build_skill_block(ctx: AppContext, project_id: str, chapter: dict) -> str:
    """章节 skill（任意粒度）：模板库 → 章/节命中 → 工法覆盖 → 预算内文本。

    未配置模板（settings.skills_template 为空）或无大纲时安全降级为空串；
    任何装载异常都不得阻断写作（skill 属"锦上添花"的硬规则注入）。
    """
    template = (ctx.settings.skills_template or "").strip()
    if not template:
        return ""
    procedure = (ctx.settings.skills_procedure or "").strip() or None
    try:
        store = SkillStore.load(DEFAULT_TEMPLATE_ROOT, template, procedure)
        outline = OutlinesRepo(ctx.db).get(project_id)
        headings = outline_sections(outline["content_md"], chapter["title"]) if outline else ()
        effective = store.resolve(chapter["title"], headings)
        return render_skill_block(effective, budget=_SKILL_BUDGET)
    except Exception:
        logger.warning("skill 装载失败，按无 skill 处理", exc_info=True)
        return ""


async def assemble_writing_context(ctx: AppContext, project_id: str, chapter: dict,
                                   experiences: list[dict] | None = None) -> dict:
    """切片 5 流水线装配入口：五块文本 + 截断后的本章要点 + target_chars。

    `outline_note` 为按 §11.2 截断至 300 字的本章要点（写作提示词与评审输入
    都应使用它，而非章节的原始 note）。experiences=None → 召回 preference+
    structure（§12.4，切片 6）；显式传列表则覆盖（测试/特殊场景）。
    """
    import asyncio

    from solution_writer.repositories.experiences import ExperiencesRepo
    from solution_writer.services.experiences import query_words
    from solution_writer.services.summary import build_summaries_block

    chapters = await asyncio.to_thread(ChaptersRepo(ctx.db).list_toc, project_id)
    params = await asyncio.to_thread(ParamsRepo(ctx.db).list_by_project, project_id)
    conflict_keys = await asyncio.to_thread(
        ParamsRepo(ctx.db).conflict_group_keys, project_id)
    selected = select_params(params, chapter["title"], chapter.get("outline_note", ""))
    summaries = await build_summaries_block(
        ctx, project_id, chapter["order_index"] - 1)
    target = await asyncio.to_thread(resolve_target_chars, ctx, project_id, chapter)
    note = chapter.get("outline_note", "")[:_CHAPTER_NOTE_LIMIT]
    skill_block = await asyncio.to_thread(build_skill_block, ctx, project_id, chapter)
    if experiences is None:
        experiences = await asyncio.to_thread(
            ExperiencesRepo(ctx.db).recall, project_id, ["preference", "structure"],
            query_words(chapter["title"], chapter.get("outline_note", "")))
    return {
        "outline_toc": build_outline_toc(chapters),
        "outline_note": note,
        "chapter_block": f"{chapter['title']}\n{note}".rstrip(),
        "params_block": format_params_block(selected, conflict_keys),
        "summaries": summaries,
        "experience_block": format_experience_block(experiences or []),
        "skill_block": skill_block,
        "target_chars": target,
    }