"""逐章写作流水线（docs/m2-design.md §11.1/§11.5/§11.6/§13.3/§13.4）。

前半为纯函数（提示词装配/评审 JSON 解析/续写标题剥离/API 序列化），可独立
单测；受理事务与流水线编排在后半。经验注入：写作 preference+structure（经
assemble）、评审 review（切片 6，§12.4）。
"""

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.events import publish
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.context import (
    assemble_writing_context,
    format_experience_block,
)
from solution_writer.services.experiences import query_words
from solution_writer.services.ingest import get_project_lock
from solution_writer.services.summary import regenerate_summary
from solution_writer.toolkit_assembly import build_project_toolkit

__all__ = ["REVIEW_PROMPT", "accept_chapter_generate", "build_review_input",
           "build_writing_prompt", "chapter_detail", "chapter_list_item",
           "parse_review_issues", "run_chapter_generate", "strip_repeated_heading"]

logger = logging.getLogger(__name__)

_WRITING_PROMPT = """你是技术方案写作助手。目标：为「{project_name}」撰写第 {order_index}/{total} 章。

本章：{title}
本章要点：{outline_note}
全文大纲：{outline_toc}
已确认参数（本章只可使用以下数值）：{params_block}
前序章节摘要：{summaries}
写作经验：{experience_block}
本章写作规范：{skill_block}

工具使用：
- 需要资料证据时用 Grep/Glob（相对路径，基准目录为本项目 files/ 目录）与 Read（必须绝对路径，
  形如 {files_dir}\\<fid>\\parsed\\full.md）；
- 引用资料时保留 citation 展示串；图片引用统一写
  ![](/api/projects/{project_id}/images/<img_id>/content)（只用检索到的真实 img_id）。

写作要求：
1. 只输出本章正文 Markdown，以 `{heading_prefix} {title}` 开头；不输出上级标题、不输出
   其他章节内容、不输出思考过程或结语。
2. 数值必须来自已确认参数；资料中未确认的数值需标注出处或省略。同名多值时按本章语境
   选择并说明依据。
3. 与前文的衔接依赖前序章节摘要，不要重复前章内容，也不要复述其结尾段落。
4. 表格用 Markdown 表格，参数须带单位；结构完整（概述—详述—结论/注意点）。
5. 篇幅目标 {target_chars} 字左右，保持信息密度，不堆砌形容词。"""

REVIEW_PROMPT = """你是技术方案评审专家。对给定章节做一次严格评审，只输出问题，不改写正文。

评审维度：
- 参数一致性：正文数值是否与「已确认参数」逐项一致；是否使用了未确认数值；
- 资料支撑：关键结论是否有资料依据（引用串是否真实来自检索结果）；
- 结构完整性：本章要点是否覆盖，是否有缺失小节；
- 前后一致性：与前序章节摘要是否有冲突或重复；
- 术语与格式：术语是否统一，表格/图片/编号是否规范；
- 规范符合性：是否满足「本章写作规范」中的要求、自检项与禁用项（缺失即提出问题）。

输出严格 JSON：
{"issues":[{"severity":"high|medium|low","type":"param|structure|consistency|citation|style",
            "quote":"正文原文片段","suggestion":"具体修改建议"}]}
无问题时输出 {"issues":[]}。"""

_REWRITE_INSTRUCTION_LIMIT = 1000

_UNPARSEABLE_ISSUE = {"severity": "medium", "type": "structure",
                      "quote": "", "suggestion": "评审输出不可解析"}


def _or_placeholder(text: str) -> str:
    return text if text else "（暂无）"


def build_writing_prompt(*, project_name: str, order_index: int, total: int,
                         level: int, title: str, outline_note: str, outline_toc: str,
                         params_block: str, summaries: str, experience_block: str,
                         target_chars: int, project_id: str, files_dir: str,
                         rewrite_instruction: str | None = None,
                         skill_block: str = "") -> str:
    """§13.3 骨架填充；空块占位「（暂无）」；重写意见追加段（2027-01-01 裁决）。"""
    prompt = _WRITING_PROMPT.format(
        project_name=project_name, order_index=order_index, total=total,
        title=title, outline_note=_or_placeholder(outline_note),
        outline_toc=outline_toc, params_block=_or_placeholder(params_block),
        summaries=_or_placeholder(summaries),
        experience_block=_or_placeholder(experience_block),
        skill_block=_or_placeholder(skill_block),
        files_dir=files_dir, project_id=project_id,
        heading_prefix="#" * level, target_chars=target_chars)
    if rewrite_instruction:
        prompt += ("\n\n用户重写意见（本次生成须优先满足）：\n"
                   + rewrite_instruction[:_REWRITE_INSTRUCTION_LIMIT])
    return prompt


def build_review_input(title: str, outline_note: str, content_md: str,
                       params_block: str, experience_block: str, summaries: str,
                       skill_block: str = "") -> str:
    """§11.5 评审输入：正文 + 要点 + 参数块 + 评审经验 + 前序摘要 + 章节规范。"""
    return (f"章节标题：{title}\n本章要点：{_or_placeholder(outline_note)}\n\n"
            f"待评审正文：\n{content_md}\n\n"
            f"已确认参数：\n{_or_placeholder(params_block)}\n\n"
            f"评审经验：\n{_or_placeholder(experience_block)}\n\n"
            f"本章写作规范（评审须逐条核对）：\n{_or_placeholder(skill_block)}\n\n"
            f"前序章节摘要：\n{_or_placeholder(summaries)}")


def parse_review_issues(text: str) -> tuple[bool, list[dict]]:
    """剥围栏解析 issues 契约；失败 → (False, 单条 medium/structure)（§11.5）。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-z]*\n?", "", stripped)
        stripped = re.sub(r"\n?```$", "", stripped)
    try:
        data = json.loads(stripped)
    except ValueError:
        return False, [dict(_UNPARSEABLE_ISSUE)]
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        return False, [dict(_UNPARSEABLE_ISSUE)]
    return True, [i for i in data["issues"] if isinstance(i, dict)]


def strip_repeated_heading(text: str, title: str) -> str:
    """续写开头若重复本章标题行则剥离该行（§11.6）。"""
    first, _sep, rest = text.partition("\n")
    if re.match(r"^#{1,6}\s", first) and title in first:
        return rest
    return text


def _word_count(content_md: str) -> int:
    return len(re.sub(r"\s", "", content_md))


def _summary_stale(row: dict) -> bool:
    content = row.get("content_md") or ""
    if not content:
        return False
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return row.get("summary_source_hash") != digest


def _json_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def chapter_list_item(row: dict) -> dict:
    """§6.3 列表契约 + 派生字段（summary_stale/word_count/review_issue_count）。"""
    return {
        "id": row["id"], "order_index": row["order_index"], "title": row["title"],
        "level": row["level"], "status": row["status"],
        "truncated": bool(row["truncated"]), "summary": row["summary"],
        "summary_stale": _summary_stale(row),
        "stale_reasons": _json_list(row.get("stale_reasons_json")),
        "review_issue_count": len(_json_list(row.get("review_issues_json"))),
        "word_count": _word_count(row.get("content_md") or ""),
        "target_chars": row.get("target_chars"), "updated_at": row["updated_at"],
    }


def chapter_detail(row: dict, reviews: list[dict]) -> dict:
    """§6.3 详情：列表字段 + outline_note/content_md/错误 + 评审历史。"""
    item = chapter_list_item(row)
    item.update({
        "outline_note": row.get("outline_note", ""),
        "content_md": row.get("content_md") or "",
        "error_code": row.get("error_code"), "error_message": row.get("error_message"),
        "reviews": [{"round": r["round"], "issues": _json_list(r["issues_json"]),
                     "applied": bool(r["applied"]), "created_at": r["created_at"]}
                    for r in reviews],
    })
    return item


# ------------------------------------------------------------ 受理事务


def accept_chapter_generate(db, project_id: str, chapter_id: str,
                            target_chars: int | None = None,
                            rewrite_instruction: str | None = None) -> dict | None:
    """受理单事务（§5.5 拒绝而非排队）：查在途 → 建 run → 章置 writing。

    同事务删既有 reviews（round 从 0 重计）、清错误/truncated/上一轮评审问题
    与摘要（避免列表派生字段与 chapter_reviews 冲突）、可选落 target_chars；
    completed 阶段受理 → writing（§5.1 C1）。在途 → None。
    调用方经一次 asyncio.to_thread 进入；返回 {"run", "stage_changed"}。
    """
    conn = db.conn()
    conn.execute("BEGIN")
    try:
        runs = RunsRepo(db)
        if runs.find_running(project_id):
            conn.execute("ROLLBACK")
            return None
        instruction = (rewrite_instruction or "")[:_REWRITE_INSTRUCTION_LIMIT] or None
        run = runs.create(project_id, "chapter", chapter_id=chapter_id,
                          meta_json=json.dumps({"rewrite_instruction": instruction},
                                               ensure_ascii=False))
        chapters = ChaptersRepo(db)
        fields = {"status": "writing", "error_code": None, "error_message": None,
                  "truncated": 0, "review_issues_json": "[]",
                  "summary": "", "summary_source_hash": None}
        if target_chars is not None:
            fields["target_chars"] = target_chars
        chapters.update(chapter_id, **fields)
        chapters.delete_reviews(chapter_id)
        projects = ProjectRepo(db)
        stage_changed = projects.get_stage(project_id) == "completed"
        if stage_changed:
            projects.set_stage(project_id, "writing")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return {"run": run, "stage_changed": stage_changed}


# ------------------------------------------------------------ 流水线编排

_CONTINUE_INSTRUCTION = "继续输出，不要重复已输出内容，不要重新写标题。"
_REWRITE_INSTRUCTION = ("请重写本章正文。只修问题、保持结构，不新增未经资料支持的事实。\n\n"
                        "当前正文：\n{content_md}\n\n评审问题：\n{issues_json}")


async def _one_stream(ctx: AppContext, project_id: str, chapter_id: str,
                      agent, user_text: str,
                      streamed: list[str] | None = None) -> tuple[str, bool]:
    """一次流式写作调用：delta 累积 + SSE 推送；返回 (全文, 是否 length 截断)。

    `streamed` 为调用方共享的增量缓冲（异常中断时写回已生成正文，§11.1）。
    """
    from agentscope.event import ReplyFinishedReason, TextBlockDeltaEvent
    from agentscope.message import Msg

    parts: list[str] = []
    truncated = False
    async for ev in agent.reply_stream(
            Msg(name="user", role="user",
                content=[{"type": "text", "text": user_text}]),
            yield_final_msg=True):
        if isinstance(ev, TextBlockDeltaEvent):
            parts.append(ev.delta)
            if streamed is not None:
                streamed.append(ev.delta)
            publish(ctx, project_id, "chapter.delta",
                    {"chapter_id": chapter_id, "delta": ev.delta})
        elif isinstance(ev, Msg):
            truncated = getattr(ev, "finished_reason", None) == ReplyFinishedReason.LENGTH
    return "".join(parts), truncated


async def _write_with_continuations(ctx: AppContext, project_id: str, chapter_id: str,
                                    agent, user_text: str, title: str,
                                    max_continuations: int,
                                    streamed: list[str] | None = None
                                    ) -> tuple[str, bool, int]:
    """§11.6：length → 续写 ≤max 次（剥离重复标题行）；仍 length → truncated。

    `streamed` 每轮写作从零累积、成功收尾即清空：异常时其中留存的正是本轮
    已生成（但未清洗）的正文，供失败路径写回。
    """
    if streamed is not None:
        streamed.clear()
    text, truncated = await _one_stream(ctx, project_id, chapter_id, agent, user_text,
                                        streamed)
    continuations = 0
    while truncated and continuations < max_continuations:
        more, truncated = await _one_stream(ctx, project_id, chapter_id, agent,
                                            _CONTINUE_INSTRUCTION, streamed)
        text += strip_repeated_heading(more, title)
        continuations += 1
    if streamed is not None:
        streamed.clear()
    return text, truncated, continuations


async def run_chapter_generate(ctx: AppContext, project_id: str,
                               chapter_id: str, run_id: str) -> None:
    """§11.1 流水线（BackgroundTask 入口）：锁内 组装 → 写作 → 评审/重写 →
    摘要 → awaiting_confirm；任一步异常 → failed + 部分正文写回（不自动重试）。
    """
    from agentscope.agent import Agent
    from agentscope.message import Msg
    from agentscope.permission import PermissionBehavior, PermissionDecision
    from agentscope.tool import FunctionTool

    from solution_writer.services.retrieval_tools import locate_chunk

    settings = ctx.settings
    runs = RunsRepo(ctx.db)
    chapters = ChaptersRepo(ctx.db)
    run = runs.get(run_id) or {}
    try:
        instruction = json.loads(run.get("meta_json") or "{}").get("rewrite_instruction")
    except ValueError:
        instruction = None
    partial = ""
    streamed: list[str] = []      # 当前轮已流出但未清洗的正文（异常写回用，§11.1）

    def _fail(code: str, message: str) -> None:
        # 优先写回当前轮已流出的增量（用户已看到的内容），否则上一份完整稿
        text = "".join(streamed) or partial
        if text:
            chapters.update(chapter_id, content_md=text)
        chapters.update(chapter_id, status="failed", error_code=code,
                        error_message=message)
        runs.mark_finished(run_id, "failed", error_code=code, error_message=message,
                           meta_json=json.dumps({"retryable": True,
                                                 "rewrite_instruction": instruction},
                                                ensure_ascii=False))
        publish(ctx, project_id, "chapter.failed",
                {"chapter_id": chapter_id, "error_code": code, "retryable": True})

    async with get_project_lock(ctx, project_id):
        try:
            chapter = await asyncio.to_thread(chapters.get, chapter_id)
            project = await asyncio.to_thread(ProjectRepo(ctx.db).get, project_id)
            files_dir = (Path(settings.data_dir) / "projects" / project_id / "files")
            await asyncio.to_thread(files_dir.mkdir, parents=True, exist_ok=True)
            blocks = await assemble_writing_context(ctx, project_id, chapter)
            review_items = await asyncio.to_thread(
                ExperiencesRepo(ctx.db).recall, project_id, ["review"],
                query_words(chapter["title"], blocks["outline_note"]))
            review_experience = format_experience_block(review_items)
            total = (await asyncio.to_thread(chapters.counts, project_id))["chapters_total"]
            prompt = build_writing_prompt(
                project_name=project["name"] if project else "",
                order_index=chapter["order_index"], total=total,
                level=chapter["level"], title=chapter["title"],
                outline_note=blocks["outline_note"],
                outline_toc=blocks["outline_toc"], params_block=blocks["params_block"],
                summaries=blocks["summaries"],
                experience_block=blocks["experience_block"],
                target_chars=blocks["target_chars"], project_id=project_id,
                files_dir=str(files_dir.resolve()), rewrite_instruction=instruction,
                skill_block=blocks["skill_block"])
            publish(ctx, project_id, "chapter.started",
                    {"chapter_id": chapter_id, "order_index": chapter["order_index"],
                     "title": chapter["title"]})

            tk = await build_project_toolkit(files_dir)
            model = ctx.model_factory("writing")
            runs.set_model(run_id, getattr(model, "model", ""))
            agent = Agent(name="writer", system_prompt=prompt, model=model, toolkit=tk)
            content, truncated, continuations = await _write_with_continuations(
                ctx, project_id, chapter_id, agent, "请撰写本章正文。",
                chapter["title"], settings.max_continuations, streamed)
            partial = content

            review_tk = await build_project_toolkit(files_dir)
            await review_tk.add_tool(FunctionTool(
                func=lambda file, line: locate_chunk(ctx, project_id, file, line),
                name="locate_chunk",
                description="把资料行号定位为 citation（file 相对项目 files/ 目录，line 1 起）",
                input_schema={"type": "object",
                              "properties": {"file": {"type": "string"},
                                             "line": {"type": "integer"}},
                              "required": ["file", "line"]},
                permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                              message="")))
            round_no = 0
            rewrites = 0
            last_issues: list[dict] = []
            while True:
                reviewer = Agent(name="reviewer", system_prompt=REVIEW_PROMPT,
                                 model=ctx.model_factory("review"), toolkit=review_tk)
                reply = await reviewer.reply(Msg(
                    name="user", role="user",
                    content=[{"type": "text", "text": build_review_input(
                        chapter["title"], blocks["outline_note"], content,
                        blocks["params_block"], review_experience,
                        blocks["summaries"], blocks["skill_block"])}]))
                ok, issues = parse_review_issues(reply.get_text_content() or "")
                review = await asyncio.to_thread(
                    chapters.add_review, chapter_id, round_no,
                    json.dumps(issues, ensure_ascii=False), content, 0)
                publish(ctx, project_id, "chapter.review",
                        {"chapter_id": chapter_id, "round": round_no,
                         "issue_count": len(issues)})
                last_issues = issues
                if not issues or not ok or rewrites >= settings.max_rewrites:
                    break
                rewriter = Agent(name="writer", system_prompt=prompt,
                                 model=ctx.model_factory("writing"), toolkit=tk)
                content, r_truncated, r_conts = await _write_with_continuations(
                    ctx, project_id, chapter_id, rewriter,
                    _REWRITE_INSTRUCTION.format(
                        content_md=content,
                        issues_json=json.dumps(issues, ensure_ascii=False)),
                    chapter["title"], settings.max_continuations, streamed)
                partial = content
                truncated = truncated or r_truncated
                continuations += r_conts
                await asyncio.to_thread(chapters.mark_review_applied, review["id"])
                rewrites += 1
                round_no += 1

            await asyncio.to_thread(
                chapters.update, chapter_id, content_md=content,
                review_issues_json=json.dumps(last_issues, ensure_ascii=False),
                truncated=int(truncated))
            chapter = await asyncio.to_thread(chapters.get, chapter_id)
            summary_stale = await regenerate_summary(ctx, chapter)
            await asyncio.to_thread(chapters.update, chapter_id,
                                    status="awaiting_confirm",
                                    stale_reasons_json="[]")
            runs.mark_finished(run_id, "succeeded", meta_json=json.dumps(
                {"rounds": round_no + 1, "rewrites": rewrites,
                 "continuations": continuations, "truncated": bool(truncated),
                 "issue_count": len(last_issues),
                 "rewrite_instruction": instruction}, ensure_ascii=False))
            publish(ctx, project_id, "chapter.awaiting_confirm",
                    {"chapter_id": chapter_id, "order_index": chapter["order_index"],
                     "issues": last_issues, "truncated": bool(truncated),
                     "summary_stale": summary_stale})
        except sqlite3.Error as e:              # 章节 error_code 收敛到 §5.6 取值集合
            logger.error("章节 %s 数据库异常: %s", chapter_id, e)
            _fail("model_error", str(e) or type(e).__name__)
        except Exception as e:  # noqa: BLE001 — 模型/工具异常统一 model_error
            _fail("model_error", str(e) or type(e).__name__)