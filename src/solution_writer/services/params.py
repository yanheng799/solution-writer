"""参数清单服务（docs/m2-design.md §9）。

纯函数（归一/合并/截断/抑制）可独立单测；抽取编排 run_params_extract 在本
文件后半（Agent ReAct 循环 + 白名单校验 + 入库 + SSE + stage 迁移）。
"""

import json
import re
import unicodedata

from solution_writer.app_context import AppContext
from solution_writer.events import publish
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.retrieval_tools import wrap_search_ranked

__all__ = ["filter_suppressed", "merge_candidates", "normalize_name",
           "run_params_extract", "truncate_candidates"]

_CITATION_CAP = 5
_TRUNCATE_LIMIT_DEFAULT = 60

_EXTRACT_PROMPT = """你是技术方案参数提取助手。目标：在项目资料中找到所有可作为方案核心数据的参数
（设备型号/数量/规格、用户规模、带宽、工期、预算、面积、温度等级等）。

可用工具：
- search_ranked(query, category, top_k)：关键词 ranked 检索，返回带 citation 的片段；
- locate_chunk(file, line)：把行号定位为 citation（agentic 模式）；
- Grep/Read/Glob：直接检索解析后的 markdown（Grep/Glob 用相对路径，Read 用绝对路径）。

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


def normalize_name(name: str) -> str:
    """§9.2：去首尾空白、合并连续空白、全角数字字母与括号转半角；转小写。"""
    s = name.strip()
    s = unicodedata.normalize("NFKC", s)            # 全角空格/字符 → 半角（标准 NFKC）
    s = re.sub(r"\s+", " ", s)
    return s.lower()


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


def truncate_candidates(cands: list[dict], conflict_keys: set[tuple],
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

    run 审计（§5.5）；SSE started/completed/failed（§7）；失败 → run
    failed(model_error) 且 stage 保持不变（§5.1）；成功 → materials→params_pending。
    """
    from agentscope.agent import Agent
    from agentscope.message import Msg
    from agentscope.tool import FunctionTool

    settings = ctx.settings
    runs = RunsRepo(ctx.db)
    publish(ctx, project_id, "params.extract.started", {"run_id": run_id})
    whitelist: set[str] = set()
    try:
        ranked = wrap_search_ranked(ctx, project_id, whitelist=whitelist)
        from agentscope.permission import PermissionBehavior, PermissionDecision

        tool = FunctionTool(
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
            # D26 单用户本地 + 服务端编排内部工具循环：无用户交互层，显式放行
            # （默认 ASK 会让 Agent.reply 挂起等待确认）
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                          message=""))
        from agentscope.tool import Toolkit

        tk = Toolkit()
        await tk.add_tool(tool)
        agent = Agent(name="extractor", system_prompt=_EXTRACT_PROMPT,
                      model=ctx.model_factory(), toolkit=tk)
        reply = await agent.reply(Msg(name="user", role="user", content=[{"type": "text", "text": "开始抽取本项目参数"}]))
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
        rejected = ParamsRepo(ctx.db).find_suppressed_keys(project_id)
        cands = filter_suppressed(cands, rejected)
        kept, truncated = truncate_candidates(
            cands, conflict_keys, limit=settings.param_candidate_limit)

        # 引用白名单校验（§9.2）：白名单外丢弃 + note 标记；citations 截 5
        rows = []
        for c in kept:
            verified = [c for c in c["citations"] if c in whitelist]
            note = c["note"]
            if len(verified) < len(c["citations"]):
                note = (note + " citation_unverified").strip()
            rows.append({"canonical_name": c["canonical_name"], "unit": c["unit"],
                         "value": c["value"], "kind": c["kind"],
                         "occurrences": c["occurrences"],
                         "citations_json": json.dumps(verified, ensure_ascii=False),
                         "note": note})
        ParamsRepo(ctx.db).bulk_insert_candidates(project_id, rows)

        conflict_count = len(conflict_keys)
        runs.mark_finished(run_id, "succeeded", meta_json=json.dumps(
            {"item_count": len(rows), "conflict_group_count": conflict_count,
             "truncated": truncated}, ensure_ascii=False))
        publish(ctx, project_id, "params.extract.completed", {
            "run_id": run_id, "item_count": len(rows),
            "conflict_group_count": conflict_count, "truncated": truncated})
        # 阶段迁移（§5.1：materials → params_pending；重抽取不回退）
        stage = ProjectRepo(ctx.db).get_stage(project_id)
        if stage == "materials":
            ProjectRepo(ctx.db).set_stage(project_id, "params_pending")
            publish(ctx, project_id, "project.stage", {"stage": "params_pending"})
    except Exception as e:  # noqa: BLE001 — 模型/解析/工具异常统一 model_error
        runs.mark_finished(run_id, "failed", error_code="model_error",
                           error_message=str(e) or type(e).__name__,
                           meta_json=json.dumps({"retryable": True}))
        publish(ctx, project_id, "params.extract.failed",
                {"run_id": run_id, "error_code": "model_error", "retryable": True})
