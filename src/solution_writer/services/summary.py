"""章节摘要与 rollup 压缩（docs/m2-design.md §11.3/§11.4，A5/A7）。

摘要：评审后独立轻量调用（purpose=summary，温度 0.2，max_tokens 512），
≤300 字四段结构化；落 summary + sha256(content_md)；重算失败不阻断（保旧值，
派生 summary_stale）。rollup：前序摘要超预算 → 缓存 → 模型压缩 → 硬截断。
"""

import asyncio
import hashlib
import logging

from solution_writer.app_context import AppContext
from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo

__all__ = ["build_summaries_block", "generate_summary_text", "hard_truncate_summaries",
           "regenerate_summary", "store_summary"]

logger = logging.getLogger(__name__)

_SUMMARY_CHAR_LIMIT = 300

SUMMARY_PROMPT = """为下面章节生成不超过 300 字的结构化摘要，供后续章节写作参考。
固定四段（用短标签，不写其他内容）：
结论：本章确定的方案结论（1–2 句）
决策：本章做出的关键设计选择及理由（1–2 句）
参数：本章引用的参数名与数值，原样保留数值与单位
约束：对后续章节的约束点（接口/前置条件/不可变更项）
只写事实，不评价文风，不引入章节中没有的信息。"""

COMPRESS_PROMPT = """把以下「前序章节摘要集合」压缩到 {budget} 字以内，供后续章节写作使用。
要求：只做删减与合并，不引入任何新事实；所有参数数值必须原样保留；保留章节先后顺序；
不要添加评价或总述性结论。"""


async def _call_text_model(ctx: AppContext, system_prompt: str, user_text: str) -> str:
    """无工具纯文本调用（§14）；FakeModel 经 model_factory 注入。"""
    from agentscope.agent import Agent
    from agentscope.message import Msg

    agent = Agent(name="summary", system_prompt=system_prompt,
                  model=ctx.model_factory("summary"))
    reply = await agent.reply(Msg(name="user", role="user",
                                  content=[{"type": "text", "text": user_text}]))
    return reply.get_text_content() or ""


async def generate_summary_text(ctx: AppContext, title: str, content_md: str) -> str:
    text = await _call_text_model(ctx, SUMMARY_PROMPT,
                                  f"章节标题：{title}\n\n{content_md}")
    return text.strip()[:_SUMMARY_CHAR_LIMIT]


def store_summary(db, chapter_id: str, content_md: str, summary: str) -> None:
    """单事务：summary + hash 落库，rollup 自该章起失效（A7/T-12）。

    调用方经一次 asyncio.to_thread 进入（CLAUDE.md 事务规则）。
    """
    conn = db.conn()
    repo = ChaptersRepo(db)
    chapter = repo.get(chapter_id)
    conn.execute("BEGIN")
    try:
        repo.update(chapter_id, summary=summary,
                    summary_source_hash=hashlib.sha256(
                        content_md.encode("utf-8")).hexdigest())
        RollupsRepo(db).invalidate_from(chapter["project_id"], chapter["order_index"])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


async def regenerate_summary(ctx: AppContext, chapter: dict) -> bool:
    """重算摘要；返回 summary_stale（失败保旧值不阻断，§11.3）。"""
    try:
        text = await generate_summary_text(ctx, chapter["title"], chapter["content_md"])
        await asyncio.to_thread(store_summary, ctx.db, chapter["id"],
                                chapter["content_md"], text)
    except Exception as e:  # noqa: BLE001 — 模型/DB 失败均不阻断确认
        logger.warning("章节 %s 摘要重算失败（summary_stale）: %s", chapter["id"], e)
        return True
    return False


def hard_truncate_summaries(entries: list[tuple[int, str]],
                            budget: int) -> tuple[str, int]:
    """保留距当前章最近的摘要，从最早章开始丢弃（§11.4 步骤 3）。

    entries 按 order_index 升序；返回 (拼接文本, 丢弃章数)。
    """
    kept: list[tuple[int, str]] = []
    used = 0
    for order, text in reversed(entries):
        if used + len(text) + 1 > budget and kept:
            break
        kept.append((order, text))
        used += len(text) + 1
    kept.reverse()
    return "\n".join(t for _, t in kept), len(entries) - len(kept)


async def build_summaries_block(ctx: AppContext, project_id: str,
                                upto_order_index: int) -> str:
    """第 1..upto 章非空摘要拼接；超预算 → rollup 缓存 → 模型压缩 → 硬截断。"""
    budget = ctx.settings.context_summary_budget
    chapters = await asyncio.to_thread(ChaptersRepo(ctx.db).list_by_project, project_id)
    picked = [c for c in chapters
              if c["order_index"] <= upto_order_index and c["summary"]]
    if not picked:
        return ""
    entries = [(c["order_index"], c["summary"]) for c in picked]
    text = "\n".join(t for _, t in entries)
    if len(text) <= budget:
        return text

    rollups = RollupsRepo(ctx.db)
    cached = await asyncio.to_thread(rollups.get, project_id, upto_order_index)
    if cached:
        compressed = cached["content"]
    else:
        labeled = "\n\n".join(f"第{o}章摘要：\n{t}" for o, t in entries)
        try:
            compressed = await _call_text_model(
                ctx, COMPRESS_PROMPT.format(budget=budget), labeled)
        except Exception as e:  # noqa: BLE001 — 压缩失败不阻断，退硬截断
            logger.warning("项目 %s rollup 压缩失败，退硬截断: %s", project_id, e)
            compressed = ""
        if compressed:
            await asyncio.to_thread(rollups.put, project_id, upto_order_index,
                                    compressed, [c["id"] for c in picked])
    if compressed and len(compressed) <= budget:
        return compressed
    truncated, dropped = hard_truncate_summaries(entries, budget)
    logger.warning("项目 %s 前序摘要超预算，硬截断丢弃 %d 章", project_id, dropped)
    return truncated