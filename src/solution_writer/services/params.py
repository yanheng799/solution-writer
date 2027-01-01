"""参数清单服务（docs/m2-design.md §9）。

纯函数（归一/合并/截断/抑制）可独立单测；抽取编排 run_params_extract 在本
文件后半（Agent ReAct 循环 + 白名单校验 + 入库 + SSE + stage 迁移）。
"""

import asyncio
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

from solution_writer.app_context import AppContext
from solution_writer.db import utc_now
from solution_writer.events import publish
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.ingest import get_project_lock
from solution_writer.services.retrieval_tools import wrap_locate_chunk, wrap_search_ranked
from solution_writer.toolkit_assembly import build_project_toolkit

__all__ = ["build_extract_prompt", "filter_suppressed", "link_stale_chapters",
           "merge_candidates", "normalize_name", "run_params_extract",
           "stale_hit", "store_extracted_candidates", "truncate_candidates"]


def stale_hit(content_md: str, name: str, old_value: str) -> bool:
    """§9.5 命中：正文与名/旧值双方去全部空白 + casefold 后 contains（裁决 3）。"""
    text = re.sub(r"\s+", "", content_md or "").casefold()
    if not text:
        return False
    for key in (name, old_value):
        k = re.sub(r"\s+", "", key or "").casefold()
        if k and k in text:
            return True
    return False


def link_stale_chapters(db, project_id: str, before: dict, after: dict) -> list[dict]:
    """§9.5 联动动作：confirmed 章命中旧名/旧值 → stale + 追加 reason。

    在调用方单事务内执行（不自带事务，裁决 1）；同 param_id 不重复追加；
    返回 [{"chapter_id", "reason"}] 供协程体内逐章发布 chapter.stale。
    """
    hits: list[dict] = []
    chapters = ChaptersRepo(db)
    for row in chapters.list_full(project_id):
        if row["status"] != "confirmed":
            continue
        if not stale_hit(row["content_md"] or "",
                         before["canonical_name"], before["value"]):
            continue
        try:
            reasons = json.loads(row["stale_reasons_json"] or "[]")
        except ValueError:
            reasons = []
        reason = {"param_id": before["id"], "name": after["canonical_name"],
                  "old_value": before["value"], "new_value": after["value"],
                  "detected_at": utc_now()}
        if not any(r.get("param_id") == before["id"] for r in reasons):
            reasons.append(reason)
        chapters.update(row["id"], status="stale",
                        stale_reasons_json=json.dumps(reasons, ensure_ascii=False))
        hits.append({"chapter_id": row["id"], "reason": reason})
    return hits


def store_extracted_candidates(db, project_id: str, rows: list[dict]) -> int:
    """重抽取入库（§6.3，审查修复 C2）：单事务——先删全部 candidate，
    再跳过与既有 (规范名,单位,值) 相同的新候选（含 rejected 抑制与
    confirmed/modified/user 行去重），余下 bulk 插入。

    调用方经一次 asyncio.to_thread 进入（CLAUDE.md 事务规则：跨 to_thread
    可能换连接，事务必须整体在一个同步函数内）。返回实际插入数。
    """
    conn = db.conn()
    repo = ParamsRepo(db)
    conn.execute("BEGIN")
    try:
        repo.delete_candidates(project_id)
        existing = repo.find_existing_keys(project_id)
        fresh = [r for r in rows
                 if (r["canonical_name"], r["unit"], r["value"]) not in existing]
        repo.bulk_insert_candidates(project_id, fresh)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(fresh)


_CITATION_CAP = 5
_TRUNCATE_LIMIT_DEFAULT = 60

_EXTRACT_PROMPT_HEAD = """你是技术方案参数提取助手。目标：在项目资料中找到所有可作为方案核心数据的参数
（设备型号/数量/规格、用户规模、带宽、工期、预算、面积、温度等级等）。

可用工具：
{tools}

规则：
1. 只提取资料中明确出现的事实；不推断、不换算、不补全。
2. 名称用规范名词短语（如「核心交换机型号」「工期」「机房面积」），单位与数值分离
   （「90 天」→ name=工期, value=90, unit=天）。
3. 同名同值合并为一条，citations 最多 5 条；同名不同值分条输出。
4. citations 必须原样复制工具返回的 citation 串，不得自行编造。
5. 同一表头下重复记录超过 10 行的表格，不逐行抽取，只输出 1 条 kind=table：
   name=表标题/章节名，value=「列: …；取值域: …」摘要。
6. 找不到参数时输出 {"params": []}。

输出：严格 JSON，不要额外文字：
{"params":[{"kind":"item|table","name":"…","value":"…","unit":"…","citations":["…"]}]}
"""

#: 按 param_retrieval 列出的工具说明（与 run_params_extract 的装配同源）
_TOOL_DOCS = {
    "ranked": ("- search_ranked(query, category, top_k)：关键词 ranked 检索，"
               "返回带 citation 的片段；"),
    "agentic": ("- locate_chunk(file, line)：把行号定位为 citation；\n"
                "- Grep/Read/Glob：直接检索解析后的 markdown"
                "（Grep/Glob 用相对路径，Read 用绝对路径）。"),
}


def build_extract_prompt(mode: str) -> str:
    """按抽取通道生成提示词（切片 8 裁决 1 补位：提示词与装配同源）。

    只列本次真正装配的工具，避免模型调用未注册工具导致该通道指标虚低、
    A/B 对照失真。
    """
    lines = [_TOOL_DOCS[m] for m in ("ranked", "agentic")
             if mode in (m, "both")]
    return _EXTRACT_PROMPT_HEAD.replace("{tools}", "\n".join(lines))


def normalize_name(name: str) -> str:
    """§9.2 逐字：去首尾空白、合并连续空白、全角数字字母与括号转半角。

    不做小写化（审查修复 I10：规格三条归一规则无大小写转换，
    「S12700E」等型号的大小写是用户可见语义）。
    """
    s = name.strip()
    s = unicodedata.normalize("NFKC", s)            # 全角空格/字符 → 半角（标准 NFKC）
    s = re.sub(r"\s+", " ", s)
    return s


def _merge_citations(a: list, b: list) -> list:
    merged: list = []
    for c in [*a, *b]:
        if c not in merged:
            merged.append(c)
        if len(merged) >= _CITATION_CAP:
            break
    return merged


def merge_candidates(raw_items: list[dict]) -> tuple[list[dict], set[tuple]]:
    """§9.3：分组键 (canonical_name, unit)——同 (键, value) 合并 occurrences+=1
    引用合并且 ≤5；同键不同值并存 → 冲突键集（T-10 派生）。

    输入 item 键：canonical_name/unit/value/kind/citations/note/first_seq。
    返回 (候选列表, 冲突键集 {(canonical_name, unit)})。
    """
    merged: dict[tuple, dict] = {}
    order: list[tuple] = []                       # 首次出现顺序（截断稳定序）
    for item in raw_items:
        key = (item["canonical_name"], item["unit"])
        value = item["value"]
        full_key = key + (value,)
        if full_key not in merged:
            merged[full_key] = {
                "canonical_name": item["canonical_name"], "unit": item["unit"],
                "value": value, "kind": item.get("kind", "item"),
                "occurrences": item.get("occurrences", 1),
                "citations": list(item.get("citations", [])),
                "note": item.get("note", ""), "first_seq": item.get("first_seq", 0),
            }
            order.append(full_key)
        else:
            row = merged[full_key]
            row["occurrences"] += item.get("occurrences", 1)
            row["citations"] = _merge_citations(row["citations"],
                                                item.get("citations", []))

    # 冲突组：同一 (规范名, unit) 下 DISTINCT value > 1（T-10 派生口径）
    by_key: dict[tuple, set] = {}
    for full_key, row in merged.items():
        by_key.setdefault(full_key[:2], set()).add(row["value"])
    conflict_keys = {k for k, vals in by_key.items() if len(vals) > 1}

    cands = []
    for full_key in order:
        row = merged[full_key]
        row["is_conflict"] = full_key[:2] in conflict_keys
        cands.append(row)
    return cands, conflict_keys


def truncate_candidates(cands: list[dict],
                        limit: int = _TRUNCATE_LIMIT_DEFAULT) -> tuple[list[dict], int]:
    """§9.3 截断：非冲突项按 occurrences 降序、首次出现顺序保留 limit 条；
    冲突项不占额度全保留。返回 (保留列表, 丢弃数)。"""
    conflict = [c for c in cands if c.get("is_conflict")]
    non_conflict = [c for c in cands if not c.get("is_conflict")]
    non_conflict.sort(key=lambda c: (-c["occurrences"], c.get("first_seq", 0)))
    kept = non_conflict[:limit] + conflict
    return kept, len(non_conflict) - limit if len(non_conflict) > limit else 0


def filter_suppressed(cands: list[dict], rejected_keys: set[tuple]) -> list[dict]:
    """§9.4 抑制：(canonical_name, unit, value) 命中 rejected 集的候选剔除。"""
    return [c for c in cands
            if (c["canonical_name"], c["unit"], c["value"]) not in rejected_keys]


# ------------------------------------------------------------ 抽取编排（任务 4）


def _extract_json(text: str) -> dict:
    """剥离 ```json 围栏后解析；失败抛 ValueError（→ model_error）。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-z]*\n?", "", stripped)
        stripped = re.sub(r"\n?```$", "", stripped)
    return json.loads(stripped)


async def run_params_extract(ctx: AppContext, project_id: str, run_id: str) -> None:
    """抽取编排协程（BackgroundTask 入口；docs/m2-design.md §9/§13.1）。

    - 与解析共用项目锁（§5.5/D35，审查修复 I9）；
    - run 审计（§5.5）；SSE started/completed/failed（§7）；
    - 失败 → run failed 且 stage 保持不变（§5.1）；错误分类：DB 错误 →
      internal_error，模型/JSON/工具异常 → model_error(retryable)；
    - 成功 → materials→params_pending（重抽取不回退）。
    """
    from agentscope.agent import Agent
    from agentscope.message import Msg
    from agentscope.permission import PermissionBehavior, PermissionDecision
    from agentscope.tool import FunctionTool, Toolkit

    settings = ctx.settings
    runs = RunsRepo(ctx.db)
    publish(ctx, project_id, "params.extract.started", {"run_id": run_id})
    # 审查修复 I5：白名单存 citation 串 → hit 结构（结构化引用可落库）
    whitelist: dict[str, dict] = {}

    def _fail(code: str, message: str, retryable: bool) -> None:
        runs.mark_finished(run_id, "failed", error_code=code,
                           error_message=message,
                           meta_json=json.dumps({"retryable": retryable}))
        publish(ctx, project_id, "params.extract.failed",
                {"run_id": run_id, "error_code": code, "retryable": retryable})

    async with get_project_lock(ctx, project_id):
        try:
            # §9.1/D28 双通道装配（切片 8 裁决 1：消费 param_retrieval 配置）
            mode = settings.param_retrieval
            if mode not in ("ranked", "agentic", "both"):
                _fail("internal_error", f"未知 param_retrieval 配置: {mode}",
                      retryable=False)
                return
            # D26 单用户本地 + 服务端编排内部工具循环：无用户交互层，显式放行
            # （默认 ASK 会让 Agent.reply 挂起等待确认）
            allow = PermissionDecision(behavior=PermissionBehavior.ALLOW, message="")
            tk = Toolkit()
            if mode in ("agentic", "both"):
                files_dir = Path(settings.data_dir) / "projects" / project_id / "files"
                await asyncio.to_thread(files_dir.mkdir, parents=True, exist_ok=True)
                tk = await build_project_toolkit(files_dir)
                locate = wrap_locate_chunk(ctx, project_id, whitelist=whitelist)
                await tk.add_tool(FunctionTool(
                    func=lambda file, line: locate(file, line),
                    name="locate_chunk",
                    description="把资料行号定位为 citation（file 相对项目 files/ 目录，line 1 起）",
                    input_schema={"type": "object",
                                  "properties": {"file": {"type": "string"},
                                                 "line": {"type": "integer"}},
                                  "required": ["file", "line"]},
                    permission=allow))
            if mode in ("ranked", "both"):
                ranked = wrap_search_ranked(ctx, project_id, whitelist=whitelist)
                await tk.add_tool(FunctionTool(
                    func=lambda query, category=None, top_k=5: ranked(query, category, top_k),
                    name="search_ranked",
                    description="关键词 ranked 检索，返回带 citation 的片段",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string"},
                            "category": {"type": "string"},
                            "top_k": {"type": "integer"},
                        },
                        "required": ["query"],
                    },
                    permission=allow))
            model = ctx.model_factory("extract")
            runs.set_model(run_id, getattr(model, "model", ""))   # 审计列（Minor）
            agent = Agent(name="extractor",
                          system_prompt=build_extract_prompt(mode),
                          model=model, toolkit=tk)
            reply = await agent.reply(Msg(
                name="user", role="user",
                content=[{"type": "text", "text": "开始抽取本项目参数"}]))
            text = reply.get_text_content() or ""
            data = _extract_json(text)
            raw_items = []
            for i, p in enumerate(data.get("params", [])):
                raw_items.append({
                    "canonical_name": normalize_name(str(p.get("name", ""))),
                    "unit": str(p.get("unit", "")).strip(),
                    "value": str(p.get("value", "")),
                    "kind": p.get("kind", "item"),
                    "citations": list(p.get("citations", [])),
                    "note": "", "first_seq": i,
                })

            # 后处理链（§9.3/§9.4）
            cands, conflict_keys = merge_candidates(raw_items)
            cands = filter_suppressed(
                cands, ParamsRepo(ctx.db).find_suppressed_keys(project_id))
            kept, truncated = truncate_candidates(
                cands, limit=settings.param_candidate_limit)

            # 引用白名单校验（§9.2 + 审查修复 I5）：白名单外丢弃 + note 标记；
            # 落库结构化 citation（§8.2「结构化 citation + 展示串」）
            rows = []
            for c in kept:
                verified = [whitelist[s] for s in c["citations"] if s in whitelist]
                note = c["note"]
                if len(verified) < len(c["citations"]):
                    note = (note + " citation_unverified").strip()
                rows.append({
                    "canonical_name": c["canonical_name"], "unit": c["unit"],
                    "value": c["value"], "kind": c["kind"],
                    "occurrences": c["occurrences"],
                    "citations_json": json.dumps(
                        [{"citation": h["citation"],
                          "source_file_id": h["source_file_id"],
                          "heading_path": h["heading_path"],
                          "chunk_index": h["chunk_index"],
                          "page_numbers": h["page_numbers"]} for h in verified],
                        ensure_ascii=False),
                    "note": note})
            # 审查修复 C2：单事务入库（删 candidate → 既有键去重 → 插入）
            inserted = await asyncio.to_thread(
                store_extracted_candidates, ctx.db, project_id, rows)

            conflict_count = len(conflict_keys)
            runs.mark_finished(run_id, "succeeded", meta_json=json.dumps(
                {"item_count": inserted, "extracted": len(rows),
                 "conflict_group_count": conflict_count, "truncated": truncated},
                ensure_ascii=False))
            publish(ctx, project_id, "params.extract.completed", {
                "run_id": run_id, "item_count": inserted,
                "conflict_group_count": conflict_count, "truncated": truncated})
            # 阶段迁移（§5.1：materials → params_pending；重抽取不回退）
            stage = ProjectRepo(ctx.db).get_stage(project_id)
            if stage == "materials":
                ProjectRepo(ctx.db).set_stage(project_id, "params_pending")
                publish(ctx, project_id, "project.stage",
                        {"stage": "params_pending"})
        except sqlite3.Error as e:                 # DB 错误非模型问题（审查 Minor）
            _fail("internal_error", str(e) or type(e).__name__, retryable=True)
        except Exception as e:  # noqa: BLE001 — 模型/JSON/工具异常统一 model_error
            _fail("model_error", str(e) or type(e).__name__, retryable=True)
