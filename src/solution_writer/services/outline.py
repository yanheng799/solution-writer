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
from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.ingest import get_project_lock

__all__ = ["OutlineConflictError", "OutlineParseError", "build_outline_context",
           "confirm_outline", "extract_template_outline", "parse_outline_md",
           "run_outline_generate"]

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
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
        # 段落化（审查修复 M-2）：按空行分组、段级 strip——保留原行缩进
        # （围栏代码/嵌套列表是切片 5 写作输入，不得损毁）；围栏内空行不分段
        paragraphs: list[str] = []
        buf: list[str] = []
        in_fence = False
        fence_mark = ""
        for ln in lines:
            fence = _FENCE_RE.match(ln.strip())
            if fence:
                mark = fence.group(1)
                if not in_fence:
                    in_fence, fence_mark = True, mark
                elif mark == fence_mark:
                    in_fence, fence_mark = False, ""
                buf.append(ln)
                continue
            if not in_fence and not ln.strip():
                if buf:
                    paragraphs.append("\n".join(buf).strip())
                    buf = []
            else:
                buf.append(ln)
        if buf:
            paragraphs.append("\n".join(buf).strip())
        sec["note"] = "\n".join(p for p in paragraphs if p)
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

    结构经验召回不带查询词（结构规律跨章通用，按 adopt_count 排序，切片 6）。
    """
    from pathlib import Path

    from solution_writer.repositories.experiences import ExperiencesRepo
    from solution_writer.services.context import format_experience_block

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

    experience_block = format_experience_block(
        ExperiencesRepo(ctx.db).recall(project_id, ["structure"], [])) or "（暂无）"
    return _OUTLINE_PROMPT.format(
        project_name=project_name, template_outline=template_outline,
        params_block=params_block, experience_block=experience_block)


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
            # 审查修复 M-1：§13.2 模板（含上下文）作 system_prompt（与 extract
            # 先例一致）；M-5：上下文组装（查库+读文件）经 to_thread
            context = await asyncio.to_thread(build_outline_context, ctx,
                                              project_id)
            agent = Agent(name="outliner", system_prompt=context, model=model)
            reply = await agent.reply(Msg(
                name="user", role="user",
                content=[{"type": "text", "text": "请输出大纲。"}]))
            content_md = (reply.get_text_content() or "").strip()
            try:
                sections = parse_outline_md(content_md)
            except OutlineParseError as e:
                _fail(f"模型输出不可解析为大纲（{e.code}）: {e.message}")
                return

            def _store() -> int:
                # 审查修复 I-1③：get+upsert 单事务（与 confirm 读一致，防交错）
                conn = ctx.db.conn()
                conn.execute("BEGIN")
                try:
                    cur = OutlinesRepo(ctx.db).get(project_id)
                    version = (cur["version"] if cur else 0) + 1
                    OutlinesRepo(ctx.db).upsert(project_id, content_md, "draft",
                                                version)
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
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


# ------------------------------------------------------------ 确认事务（任务 3）

_LOCKED_STATUSES = ("confirmed", "stale")


def _occurrence_keys(titles: list[str]) -> list[tuple[str, int]]:
    """(title, 第 k 次出现) 匹配键（§10.3 步骤 2，支持重复标题）。"""
    seen: dict[str, int] = {}
    keys = []
    for t in titles:
        seen[t] = k = seen.get(t, 0) + 1
        keys.append((t, k))
    return keys


def confirm_outline(db, project_id: str) -> dict:
    """§10.3 七步，整体单事务（调用方经一次 asyncio.to_thread 进入）。

    判定阶段只读（冲突 → OutlineConflictError，零写入）；写阶段：删未匹配 →
    偏移 -1000 → 保留章 update / 新章 create → 结构变化删 rollups →
    outlines confirmed+version+1。返回 {version, chapters, created, kept, deleted}。
    """
    outlines = OutlinesRepo(db)
    chapters = ChaptersRepo(db)
    conn = db.conn()
    conn.execute("BEGIN")            # 审查修复 I-1①：判定读库也在事务内（快照一致）
    try:
        return _confirm_in_tx(db, outlines, chapters, conn, project_id)
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _confirm_in_tx(db, outlines, chapters, conn, project_id: str) -> dict:
    row = outlines.get(project_id)
    if row is None:
        raise OutlineParseError("outline_parse_failed", "尚无大纲，请先生成或编辑")
    sections = parse_outline_md(row["content_md"])       # 空/无标题异常穿透（端点 422）

    existing = chapters.list_by_project(project_id)      # order_index 升序
    old_keys = _occurrence_keys([c["title"] for c in existing])
    old_by_key = dict(zip(old_keys, existing))
    new_keys = _occurrence_keys([s["title"] for s in sections])

    # ---- 判定阶段（只读）----
    matched: list[dict | None] = []
    used_ids: set[str] = set()
    for key in new_keys:
        ex = old_by_key.get(key)
        if ex is not None and ex["id"] not in used_ids:
            matched.append(ex)
            used_ids.add(ex["id"])
        else:
            matched.append(None)
    deleted_rows = [c for c in existing if c["id"] not in used_ids]

    conflicts: list[str] = []
    # 裁决 1a：删除 confirmed/stale 章 → 409
    for c in deleted_rows:
        if c["status"] in _LOCKED_STATUSES:
            conflicts.append(c["title"])
    # 裁决 1a：locked 章相对顺序（旧序 vs 新大纲序，均限已匹配集合）
    old_locked = [c["id"] for c in existing
                  if c["status"] in _LOCKED_STATUSES and c["id"] in used_ids]
    new_locked = [m["id"] for m in matched
                  if m is not None and m["status"] in _LOCKED_STATUSES]
    if not conflicts and old_locked != new_locked:
        by_id = {c["id"]: c["title"] for c in existing}
        conflicts.extend(by_id[i] for i in old_locked)
    # 裁决 1b：新章只允许末尾追加（writing/completed 再确认场景；首确认 kept 空自然通过）
    kept_pos = [i for i, m in enumerate(matched) if m is not None]
    new_pos = [i for i, m in enumerate(matched) if m is None]
    if kept_pos and new_pos and min(new_pos) < max(kept_pos):
        conflicts.extend(sections[i]["title"] for i in new_pos
                         if i < max(kept_pos))
    if conflicts:
        raise OutlineConflictError(conflicts)

    # ---- 写阶段（同一事务内）----
    if True:
        for c in deleted_rows:
            chapters.delete(c["id"])                     # 级联删 reviews（FK）
        if existing:
            chapters.shift_order_indexes(project_id, -1000)   # 步骤 3：规避 UNIQUE
        structural = bool(deleted_rows)
        new_rows: list[dict] = []
        for i, (sec, m) in enumerate(zip(sections, matched)):
            if m is not None:
                if m["order_index"] != i + 1:
                    structural = True
                chapters.update(m["id"], order_index=i + 1, level=sec["level"],
                                outline_note=sec["note"])
            else:
                new_rows.append({"order_index": i + 1, "title": sec["title"],
                                 "level": sec["level"], "outline_note": sec["note"]})
        if new_rows:
            chapters.bulk_create(project_id, new_rows)
            structural = True
        if structural:                                   # 步骤 5：结构变化 → rollup 全删
            RollupsRepo(db).delete_all(project_id)
    version = row["version"] + 1                         # 步骤 4：confirmed + version+1
    outlines.set_status_version(project_id, "confirmed", version)
    listing = chapters.list_by_project(project_id)
    conn.execute("COMMIT")
    return {"version": version, "chapters": listing,
            "created": len(new_rows), "kept": len(used_ids),
            "deleted": len(deleted_rows)}
