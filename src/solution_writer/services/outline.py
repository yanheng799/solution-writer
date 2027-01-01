"""大纲服务（docs/m2-design.md §10）。

本文件前半为纯函数（解析器 §10.1 / 模板骨架 §10.2），可独立单测；
生成编排与确认事务在后半（任务 2/3 追加）。
"""

import asyncio
import json
import re
import sqlite3

from solution_writer.app_context import AppContext
from solution_writer.events import publish
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.ingest import get_project_lock

__all__ = ["OutlineConflictError", "OutlineParseError", "build_outline_context",
           "extract_template_outline", "parse_outline_md", "run_outline_generate"]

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


class OutlineConflictError(Exception):
    """§10.3 再确认结构冲突（删除/重排/改标题 confirmed|stale 章、新章前插）；
    conflicts 为冲突章标题列表（api 层转 409 outline_conflict，message 列出）。"""

    def __init__(self, conflicts: list[str]) -> None:
        super().__init__("大纲结构与已确认章节冲突: " + "、".join(conflicts))
        self.conflicts = conflicts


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


# ------------------------------------------------------------ 生成编排（任务 2）

_OUTLINE_PROMPT = """你是技术方案大纲规划者。目标：为「{project_name}」规划一份技术方案的大纲。

参考材料：
- 模板结构（若有）：{template_outline}
- 已确认参数：{params_block}
- 结构类经验：{experience_block}

要求：
1. 输出 Markdown 大纲：章标题用 # / ## / ### / ####（最多四级），每个标题下用 1–3 个
   短句写本章要点（写什么、依据什么资料），不写正文、不写代码块。
2. 结构优先参考模板的章节组织；无模板时采用「项目概述 / 需求分析 / 总体设计 /
   技术方案 / 实施计划 / 风险与保障」骨架，按项目实际增删。
3. 章节数 5–12；标题具体（避免「其他」「杂项」）；要点须体现本章会用到的已确认参数。
4. 只输出大纲 Markdown，不要解释。
"""

_MAX_PARAMS_IN_CONTEXT = 60


def build_outline_context(ctx: AppContext, project_id: str) -> str:
    """§10.2 生成上下文：项目名 + 模板骨架 + 已确认参数摘要 + 经验块。

    经验块切片 3 为空占位（切片 6 接线 §12.4 structure 召回）。
    """
    from pathlib import Path

    project = ProjectRepo(ctx.db).get(project_id)
    project_name = project["name"] if project else ""

    template_outline = "（无模板）"
    for f in FileRepo(ctx.db).list_by_project(project_id):
        if f["category"] == "template" and f["parse_status"] == "completed" \
                and f["markdown_path"]:
            p = Path(f["markdown_path"])
            if p.is_file():
                template_outline = extract_template_outline(
                    p.read_text(encoding="utf-8"))
            break                                        # 多个模板取第一个（裁决 6）

    lines = []
    for item in ParamsRepo(ctx.db).list_by_project(project_id):
        if item["status"] in ("confirmed", "modified"):
            unit = f" {item['unit']}" if item["unit"] else ""
            lines.append(f"{item['canonical_name']}: {item['value']}{unit}")
        if len(lines) >= _MAX_PARAMS_IN_CONTEXT:
            break
    params_block = "\n".join(lines) or "（无）"

    return _OUTLINE_PROMPT.format(
        project_name=project_name, template_outline=template_outline,
        params_block=params_block, experience_block="（暂无）")


async def run_outline_generate(ctx: AppContext, project_id: str,
                               run_id: str) -> None:
    """大纲生成编排（BackgroundTask 入口；§10.2/§13.2）。

    项目锁内 Agent 纯文本调用（无工具，§14）；输出解析校验（无标题→run
    failed(model_error) 且不写 outlines）；成功 → upsert(draft, version+1)
    → SSE outline.completed。started 由本协程入口发布（extract 同型）。
    """
    from agentscope.agent import Agent
    from agentscope.message import Msg

    runs = RunsRepo(ctx.db)
    publish(ctx, project_id, "outline.started", {"run_id": run_id})

    def _fail(message: str) -> None:
        runs.mark_finished(run_id, "failed", error_code="model_error",
                           error_message=message,
                           meta_json=json.dumps({"retryable": True}))
        publish(ctx, project_id, "outline.failed",
                {"run_id": run_id, "error_code": "model_error"})

    async with get_project_lock(ctx, project_id):
        try:
            model = ctx.model_factory("outline")
            runs.set_model(run_id, getattr(model, "model", ""))
            agent = Agent(name="outliner",
                          system_prompt="你是技术方案大纲规划者，只输出大纲 Markdown。",
                          model=model)
            reply = await agent.reply(Msg(
                name="user", role="user",
                content=[{"type": "text",
                          "text": build_outline_context(ctx, project_id)}]))
            content_md = (reply.get_text_content() or "").strip()
            try:
                sections = parse_outline_md(content_md)
            except OutlineParseError as e:
                _fail(f"模型输出不可解析为大纲（{e.code}）: {e.message}")
                return

            def _store() -> int:
                cur = OutlinesRepo(ctx.db).get(project_id)
                version = (cur["version"] if cur else 0) + 1
                OutlinesRepo(ctx.db).upsert(project_id, content_md, "draft",
                                            version)
                return version

            version = await asyncio.to_thread(_store)
            runs.mark_finished(run_id, "succeeded", meta_json=json.dumps(
                {"version": version, "chapter_count": len(sections)}))
            publish(ctx, project_id, "outline.completed",
                    {"run_id": run_id, "version": version,
                     "chapter_count": len(sections)})
        except sqlite3.Error as e:
            runs.mark_finished(run_id, "failed", error_code="internal_error",
                               error_message=str(e) or type(e).__name__)
            publish(ctx, project_id, "outline.failed",
                    {"run_id": run_id, "error_code": "internal_error"})
        except Exception as e:  # noqa: BLE001 — 模型/工具异常统一 model_error
            _fail(str(e) or type(e).__name__)
