"""经验条目服务（docs/m2-design.md §12）。

前半为纯函数（归一化/查询词/重合度/提炼与合并输出解析/提示词），可独立单测；
后半为提炼编排（动作分流/去重合并落地/轻任务 run）与模板锚点。
经验 run 不获取项目锁、不计在途门禁（裁决 1）；失败只记日志不影响确认。
"""

import asyncio
import difflib
import json
import logging
import re
import string
import unicodedata
from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.events import publish
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo

__all__ = ["DISTILL_PROMPT", "build_distill_user_text", "edit_diff",
           "is_merge_candidate", "keyword_overlap", "normalize_content",
           "parse_distill_output", "parse_merge_output", "query_words",
           "run_experience_distill", "store_experiences", "trigger_chapter_distill",
           "trigger_template_anchors"]

logger = logging.getLogger(__name__)

_CONTENT_LIMIT = 120
_DIFF_LIMIT = 2000
_MERGE_OVERLAP = 0.7
_MERGE_LENGTH_DIFF = 0.3
_PROJECT_ONLY_SOURCES = ("edit", "rewrite", "template")

DISTILL_PROMPT = """输入：章节标题、用户动作（编辑差异 / 重写意见 / 评审问题）、相关片段。
任务：提炼可跨章节复用的写作或评审规律，输出严格 JSON：
{"experiences":[{"category":"preference|structure|review|param",
                 "content":"≤120 字祈使句式的可执行建议","scope":"project|global"}]}

规则：
1. 只提炼规律，不复述本项目具体数值与专有细节；
2. content 必须可直接作为后续写作/评审的指令（例：「表格须显式标注单位」）；
3. 单次最多 3 条；没有可复用规律时输出 {"experiences":[]}；
4. scope 默认 project；仅当规律具备跨项目通用性（模板/样例/评审共性）时才用 global。"""


def normalize_content(text: str) -> str:
    """§12.3：全角转半角 + 去空白与标点（Unicode P* 类 + ASCII 标点）。"""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            ch = " "
        elif 0xFF01 <= code <= 0xFF5E:
            ch = chr(code - 0xFEE0)
        if ch.isspace() or ch in string.punctuation \
                or unicodedata.category(ch).startswith("P"):
            continue
        out.append(ch)
    return "".join(out)


def query_words(title: str, note: str) -> list[str]:
    """§12.4：标题+要点按空白与标点切分后的 ≥3 字词条（去重保序）。"""
    seen: dict[str, None] = {}
    for part in re.split(r"[\W_]+", f"{title} {note}"):
        if len(part) >= 3:
            seen.setdefault(part)
    return list(seen)


def _bigrams(norm: str) -> set[str]:
    return {norm[i:i + 2] for i in range(len(norm) - 1)}


def keyword_overlap(a: str, b: str) -> float:
    """裁决 4：归一化字符 bigram 集合 Jaccard。"""
    ba, bb = _bigrams(normalize_content(a)), _bigrams(normalize_content(b))
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def is_merge_candidate(new_content: str, old_content: str) -> bool:
    """§12.3：重合 ≥70% 且字数差 ≤30%（相对较长者，归一化后计）。"""
    na, nb = normalize_content(new_content), normalize_content(old_content)
    if not na or not nb:
        return False
    if abs(len(na) - len(nb)) / max(len(na), len(nb)) > _MERGE_LENGTH_DIFF:
        return False
    return keyword_overlap(na, nb) >= _MERGE_OVERLAP


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-z]*\n?", "", stripped)
        stripped = re.sub(r"\n?```$", "", stripped)
    return stripped


def parse_distill_output(text: str, *, allowed_categories: set[str], source: str,
                         max_items: int = 3) -> list[dict]:
    """§12.2 契约：类别白名单、content 截 120 记日志、scope 默认 project、
    edit/rewrite/template 强制 project（global 限流入库侧，§12.4）。"""
    try:
        data = json.loads(_strip_fence(text))
    except ValueError:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("experiences"), list):
        return []
    items: list[dict] = []
    for raw in data["experiences"]:
        if len(items) >= max_items:
            break
        if not isinstance(raw, dict):
            continue
        content = str(raw.get("content") or "").strip()
        category = raw.get("category")
        if not content or category not in allowed_categories:
            continue
        if len(content) > _CONTENT_LIMIT:
            logger.warning("经验 content 超 120 字已截断: %s…", content[:30])
            content = content[:_CONTENT_LIMIT]
        scope = raw.get("scope")
        if scope not in ("project", "global") or source in _PROJECT_ONLY_SOURCES:
            scope = "project"
        items.append({"category": category, "content": content, "scope": scope})
    return items


def parse_merge_output(text: str) -> dict[int, str]:
    """裁决 5 合并契约：{"merges":[{"id":<旧id>,"content":"…"}]} → {id: content}。"""
    try:
        data = json.loads(_strip_fence(text))
    except ValueError:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("merges"), list):
        return {}
    out: dict[int, str] = {}
    for raw in data["merges"]:
        if isinstance(raw, dict) and isinstance(raw.get("id"), int) \
                and isinstance(raw.get("content"), str) and raw["content"].strip():
            out[raw["id"]] = raw["content"].strip()[:_CONTENT_LIMIT]
    return out


def edit_diff(old: str, new: str) -> str:
    """§12.1 edit 输入：unified diff 截 2k 字。"""
    diff = "\n".join(difflib.unified_diff(
        old.splitlines(), new.splitlines(),
        fromfile="原稿", tofile="编辑稿", lineterm=""))
    return diff[:_DIFF_LIMIT]


def build_distill_user_text(title: str, action_label: str, body: str,
                            allowed_categories: list[str], max_items: int) -> str:
    return (f"章节标题：{title}\n用户动作：{action_label}\n"
            f"允许类别：{'/'.join(allowed_categories)}；本次最多 {max_items} 条。\n\n"
            f"{body}")


# ------------------------------------------------------------ 去重合并落地

MERGE_PROMPT = """你是经验库合并器。输入若干组相似经验条目（每组含一条既有条目与若干新条目）。
对每组输出一条合并后的条目：保留可复用规律、去除重复表述，祈使句、≤120 字，
不引入新规律、不复述具体项目数值。
输出严格 JSON：{"merges":[{"id":<既有条目id>,"content":"合并后文本"}]}"""


async def store_experiences(ctx: AppContext, project_id: str, items: list[dict],
                            *, source: str,
                            chapter_id: str | None = None) -> tuple[int, int]:
    """§12.3：归一化去重 +1 → 合并组 ≤1 次模型批量调用 → 失败全新增。
    返回 (created, merged)。items 为 parse_distill_output 的净化输出。"""
    def _classify():
        existing = ExperiencesRepo(ctx.db).list_for_dedup(project_id)
        norms = [(e["id"], normalize_content(e["content"])) for e in existing]
        bumps: list[int] = []
        groups: dict[int, dict] = {}
        news: list[dict] = []
        extra: dict[int, int] = {}
        seen_new: dict[str, int] = {}
        for item in items:
            norm = normalize_content(item["content"])
            hit = next((eid for eid, n in norms if n == norm), None)
            if hit is not None:
                bumps.append(hit)
                continue
            if norm in seen_new:                       # 批内重复 → 首条 adopt+1
                idx = seen_new[norm]
                extra[idx] = extra.get(idx, 0) + 1
                continue
            best, best_score = None, 0.0
            for e in existing:
                if is_merge_candidate(item["content"], e["content"]):
                    score = keyword_overlap(item["content"], e["content"])
                    if score > best_score:
                        best, best_score = e["id"], score
            if best is not None:
                g = groups.setdefault(best, {"old": "", "items": []})
                g["old"] = next(e["content"] for e in existing if e["id"] == best)
                g["items"].append(item)
            else:
                seen_new[norm] = len(news)
                news.append(item)
        return bumps, groups, news, extra

    bumps, groups, news, extra = await asyncio.to_thread(_classify)
    merged_out: dict[int, str] = {}
    if groups:
        try:
            from agentscope.agent import Agent
            from agentscope.message import Msg

            payload = [{"id": eid, "existing": g["old"],
                        "new": [i["content"] for i in g["items"]]}
                       for eid, g in groups.items()]
            agent = Agent(name="merger", system_prompt=MERGE_PROMPT,
                          model=ctx.model_factory("distill"))
            reply = await agent.reply(Msg(
                name="user", role="user",
                content=[{"type": "text",
                          "text": json.dumps(payload, ensure_ascii=False)}]))
            merged_out = parse_merge_output(reply.get_text_content() or "")
        except Exception as e:  # noqa: BLE001 — 合并失败不阻断（宁多勿漏，§12.3）
            logger.warning("经验合并调用失败，全部按新增入库: %s", e)

    def _apply() -> tuple[int, int]:
        conn = ctx.db.conn()
        repo = ExperiencesRepo(ctx.db)
        # 多语句同事务（仓库约定：repo 不自带事务）；IMMEDIATE 先取写锁，
        # 使并发提炼在本事务内看到彼此的已提交插入（审查修复 C3）。
        conn.execute("BEGIN IMMEDIATE")
        try:
            for eid in bumps:
                repo.bump_adopt(eid)
            merged = 0
            final_news = list(news)
            for eid, g in groups.items():
                if eid in merged_out:
                    repo.merge_into(eid, merged_out[eid], len(g["items"]))
                    merged += 1
                else:
                    final_news.extend(g["items"])
            # 分类到落地之间可能已有并发提炼插入相同条目 → 写库时重新判定一次
            norms = [(e["id"], normalize_content(e["content"]))
                     for e in repo.list_for_dedup(project_id)]
            created = 0
            for idx, item in enumerate(final_news):
                norm = normalize_content(item["content"])
                hit = next((eid for eid, n in norms if n == norm), None)
                if hit is not None:                    # 并发提炼已插入 → 采纳而非重复新增
                    for _ in range(1 + extra.get(idx, 0)):
                        repo.bump_adopt(hit)
                    continue
                row = repo.insert(
                    scope=item["scope"], category=item["category"],
                    content=item["content"], source=source,
                    project_id=project_id if item["scope"] == "project" else None,
                    source_chapter_id=chapter_id)
                norms.append((row["id"], norm))
                created += 1
                for _ in range(extra.get(idx, 0)):
                    repo.bump_adopt(row["id"])
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return created, merged

    return await asyncio.to_thread(_apply)


# ------------------------------------------------------------ 提炼 run（轻任务）

_ACTION_LABELS = {"edit": "编辑差异", "rewrite": "重写意见",
                  "review": "评审问题", "template": "模板风格锚点"}


async def run_experience_distill(ctx: AppContext, project_id: str,
                                 run_id: str) -> None:
    """BackgroundTask 入口：读 run meta → distill 调用 → 净化 → 去重合并入库 →
    succeeded + experience.distilled；失败 failed(model_error) 只记日志（裁决 9）。"""
    from agentscope.agent import Agent
    from agentscope.message import Msg

    runs = RunsRepo(ctx.db)
    try:
        run = runs.get(run_id) or {}
        meta = json.loads(run.get("meta_json") or "{}")
        model = ctx.model_factory("distill")
        runs.set_model(run_id, getattr(model, "model", ""))
        agent = Agent(name="distiller", system_prompt=DISTILL_PROMPT, model=model)
        reply = await agent.reply(Msg(
            name="user", role="user",
            content=[{"type": "text", "text": build_distill_user_text(
                meta["title"], _ACTION_LABELS[meta["action"]], meta["body"],
                meta["allowed_categories"], meta["max_items"])}]))
        items = parse_distill_output(
            reply.get_text_content() or "",
            allowed_categories=set(meta["allowed_categories"]),
            source=meta["source"], max_items=meta["max_items"])
        created, merged = await store_experiences(
            ctx, project_id, items, source=meta["source"],
            chapter_id=meta.get("chapter_id"))
        runs.mark_finished(run_id, "succeeded", meta_json=json.dumps(
            {"action": meta["action"], "created": created, "merged": merged},
            ensure_ascii=False))
        publish(ctx, project_id, "experience.distilled",
                {"run_id": run_id, "created": created, "merged": merged,
                 "scope": "project"})
    except Exception as e:  # noqa: BLE001 — 提炼失败不影响确认（§11.7）
        logger.warning("经验提炼失败 run=%s: %s", run_id, e)
        runs.mark_finished(run_id, "failed", error_code="model_error",
                           error_message=str(e) or type(e).__name__)


_REWRITE_EXCERPT = 800


def trigger_chapter_distill(ctx: AppContext, project_id: str, chapter: dict,
                            edited_old_content: str | None = None) -> dict | None:
    """§12.1 动作分流（裁决 2：edit > rewrite > review）；建 experience run
    （轻任务，不查在途不占锁）。无动作 / 缺 key → None。调用方经 to_thread 进入。

    提炼是可选增强：建 run 阶段的任何失败只记日志并返回 None，不影响已提交的确认
    （§11.7；审查修复 C1）。"""
    if not ctx.settings.dashscope_api_key:
        return None
    try:
        title = chapter["title"]
        content = chapter.get("content_md") or ""
        if edited_old_content is not None:
            action, source = "edit", "edit"
            cats = ["preference", "structure"]
            body = edit_diff(edited_old_content, content)
        else:
            last = RunsRepo(ctx.db).latest_succeeded_for_chapter(project_id,
                                                                chapter["id"])
            instruction = None
            if last:
                try:
                    instruction = json.loads(last["meta_json"]).get("rewrite_instruction")
                except ValueError:
                    instruction = None
            if instruction:
                action, source = "rewrite", "rewrite"
                cats = ["preference", "structure"]
                reviews = ChaptersRepo(ctx.db).list_reviews(chapter["id"])
                before = reviews[0]["revised_md"] if reviews else ""
                body = (f"重写指令：{instruction}\n\n"
                        f"重写前正文（节选）：\n{before[:_REWRITE_EXCERPT]}\n\n"
                        f"重写后正文（节选）：\n{content[:_REWRITE_EXCERPT]}")
            else:
                try:
                    issues = json.loads(chapter.get("review_issues_json") or "[]")
                except ValueError:
                    issues = []
                if not issues:
                    return None
                action, source = "review", "review"
                cats = ["review"]
                slim = [{k: i.get(k) for k in ("type", "severity", "suggestion")}
                        for i in issues if isinstance(i, dict)]
                body = "评审问题：\n" + json.dumps(slim, ensure_ascii=False)
        meta = {"action": action, "title": title, "body": body,
                "allowed_categories": cats, "source": source,
                "chapter_id": chapter["id"], "max_items": 3}
        return RunsRepo(ctx.db).create(project_id, "experience",
                                       chapter_id=chapter["id"],
                                       meta_json=json.dumps(meta, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 — 提炼失败不影响确认（§11.7）
        logger.warning("经验提炼触发失败 project=%s chapter=%s: %s",
                       project_id, chapter.get("id"), e)
        return None


_TEMPLATE_EXCERPT = 4000


def trigger_template_anchors(ctx: AppContext, project_id: str) -> dict | None:
    """§12.1 模板风格锚点：大纲确认后一次性（裁决 8）；已有 template 条目 /
    无已完成模板 / 缺 key → None。调用方经 to_thread 进入。

    模板文件不可读或非 UTF-8 时跳到下一个模板；任何异常只记日志并返回 None，
    不影响已提交的大纲确认（§11.7；审查修复 C1）。"""
    if not ctx.settings.dashscope_api_key:
        return None
    try:
        if any(e["source"] == "template"
               for e in ExperiencesRepo(ctx.db).list_by_project(project_id)):
            return None
        md = None
        for f in FileRepo(ctx.db).list_by_project(project_id):
            if f["category"] != "template" or f["parse_status"] != "completed" \
                    or not f["markdown_path"]:
                continue
            try:
                md = Path(f["markdown_path"]).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                logger.warning("模板 %s 读取失败，跳过: %s", f["id"], e)
                continue
            break
        if md is None:
            return None
        project = ProjectRepo(ctx.db).get(project_id)
        meta = {"action": "template", "title": project["name"] if project else "",
                "body": "模板风格节选：\n" + md[:_TEMPLATE_EXCERPT],
                "allowed_categories": ["preference"], "source": "template",
                "chapter_id": None, "max_items": 5}
        return RunsRepo(ctx.db).create(project_id, "experience",
                                       meta_json=json.dumps(meta, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 — 提炼失败不影响确认（§11.7）
        logger.warning("模板锚点触发失败 project=%s: %s", project_id, e)
        return None