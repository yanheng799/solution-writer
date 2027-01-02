"""计算书执行编排：种子、输入合并、依赖注入、执行与快照（M4）。

约定：
- 输入 = 注册表默认值 ← 项目已存输入 ← 上游算法最新结果（按 depends_on 顺序）；
- 每次执行写一条 calc_runs（保留全部历史，可复算可审计）；
- 上游结果变化把引用它的下游标记 stale，交由前端提示「需复核」。
"""

from __future__ import annotations

import json

from solution_writer.app_context import AppContext
from solution_writer.db import Database
from solution_writer.repositories.calc import CalcRepo
from solution_writer.services.calc import engine
from solution_writer.services.calc.registry import (
    Algorithm,
    get_algorithm,
    list_algorithms,
)

__all__ = [
    "CalcError",
    "compute_all",
    "compute_item",
    "downstream_keys",
    "item_view",
    "list_views",
    "resolve_inputs",
    "seed_items",
]


class CalcError(ValueError):
    """计算书业务错误：code 供 API 映射为错误响应。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _dependents_graph() -> dict[str, list[str]]:
    """算法 key → 直接下游（依赖它的算法）列表。"""
    graph: dict[str, list[str]] = {}
    for algo in list_algorithms():
        for dep in algo.depends_on:
            graph.setdefault(dep, []).append(algo.key)
    return graph


def downstream_keys(key: str, graph: dict[str, tuple[str, ...] | list[str]]) -> list[str]:
    """传递闭包：key 变更后所有（直接或间接）依赖它的下游算法 key。"""
    seen: set[str] = set()
    queue = list(graph.get(key, ()))
    while queue:
        nxt = queue.pop(0)
        if nxt in seen:
            continue
        seen.add(nxt)
        queue.extend(graph.get(nxt, ()))
    return list(seen)


def seed_items(ctx: AppContext, project_id: str) -> list[dict]:
    """按注册表创建计算项（幂等）。D41：只 seed ready，draft 不进默认集。"""
    repo = CalcRepo(ctx.db)
    existing = {row["algorithm_key"] for row in repo.list_items(project_id)}
    created: list[dict] = []
    order = 0
    for algo in list_algorithms():
        if algo.status != "ready" or algo.key in existing:
            continue
        order += 1
        inputs = {spec.name: spec.default for spec in algo.params
                  if spec.default is not None}
        created.append(repo.create_item(
            project_id,
            algorithm_key=algo.key,
            title=algo.title,
            order_index=order,
            inputs=inputs,
            note=algo.note,
        ))
    return created


def resolve_inputs(repo: CalcRepo, item: dict, algo: Algorithm) -> tuple[dict, list[str]]:
    """合并输入并注入上游结果；返回 (参数表, 缺失项列表)。

    上游注入仅接受状态为 computed/confirmed 的上游最新结果（D41）：
    stale/failed/pending 的上游值不得当真值注入。
    """
    params: dict[str, float] = {spec.name: spec.default for spec in algo.params
                                if spec.default is not None}
    allowed = {spec.name for spec in algo.params}
    stored = json.loads(item["inputs_json"] or "{}")
    for name, value in stored.items():
        if name in allowed and isinstance(value, (int, float)):
            params[name] = float(value)

    missing: list[str] = []
    for dep_key in algo.depends_on:
        dep_item = repo.item_by_algorithm(item["project_id"], dep_key)
        run = repo.latest_run(dep_item["id"]) if dep_item else None
        if run is None or dep_item["status"] not in ("computed", "confirmed"):
            missing.append(f"{algo.input_as}（来自 {dep_key}）")
            continue
        params[algo.input_as] = float(run["value"])

    for spec in algo.params:
        if spec.name not in params:
            missing.append(spec.name)
    return params, missing


def _mark_downstream_stale(repo: CalcRepo, project_id: str, algorithm_key: str,
                           graph: dict[str, list[str]]) -> None:
    for down_key in downstream_keys(algorithm_key, graph):
        item = repo.item_by_algorithm(project_id, down_key)
        if item is not None and item["status"] in ("computed", "confirmed"):
            repo.update_item(item["id"], status="stale",
                             confirmed_by=None, confirmed_at=None)


def _run_and_mark(db: Database, item_id: str, project_id: str, algorithm_key: str,
                  graph: dict[str, list[str]], *, run_kwargs: dict,
                  passed: bool) -> None:
    """写快照 + 更新本项 + 传递闭包标下游 stale，单事务原子（D41）。"""
    conn = db.conn()
    repo = CalcRepo(db)
    conn.execute("BEGIN")
    try:
        run = repo.add_run(item_id, project_id, **run_kwargs, passed=passed)
        repo.update_item(item_id, status="computed", latest_run_id=run["id"],
                         confirmed_by=None, confirmed_at=None)
        _mark_downstream_stale(repo, project_id, algorithm_key, graph)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def compute_item(ctx: AppContext, project_id: str, item_id: str) -> dict:
    """执行单个计算项；成功返回合并视图，失败抛 CalcError。"""
    repo = CalcRepo(ctx.db)
    item = repo.get_item(item_id)
    if item is None or item["project_id"] != project_id:
        raise CalcError("calc_item_not_found", f"计算项不存在: {item_id}")
    algo = get_algorithm(item["algorithm_key"])

    if not algo.expr:
        repo.update_item(item_id, status="failed")
        raise CalcError("algorithm_incomplete",
                        f"算法「{algo.title}」公式待补（{algo.source}），暂不能计算")

    params, missing = resolve_inputs(repo, item, algo)
    if missing:
        repo.update_item(item_id, status="failed")
        raise CalcError("calc_inputs_missing", "缺少计算输入：" + "、".join(missing))

    try:
        outcome = engine.run_expr(algo.expr, params, algo.unit, list(algo.checks))
    except engine.ExprError as exc:
        repo.update_item(item_id, status="failed")
        raise CalcError("calc_expression_error", str(exc)) from exc

    passed = all(check.passed for check in outcome.checks)
    checks = [
        {"key": c.key, "expr": c.expr, "rule": c.rule, "limit": c.limit,
         "value": c.value, "passed": c.passed}
        for c in outcome.checks
    ]
    run_kwargs = {
        "value": outcome.value, "unit": outcome.unit, "substituted": outcome.substituted,
        "latex": outcome.latex, "latex_symbolic": outcome.latex_symbolic,
        "inputs": params, "checks": checks,
    }
    _run_and_mark(ctx.db, item_id, project_id, algo.key, _dependents_graph(),
                  run_kwargs=run_kwargs, passed=passed)
    return item_view(repo, repo.get_item(item_id))  # type: ignore[arg-type]


def compute_all(ctx: AppContext, project_id: str) -> dict:
    """执行全部待算项（pending/stale/failed）；confirmed/computed 跳过不重跑（D41）。

    返回 {computed, skipped, failed:[{key, code, message}]}。
    """
    repo = CalcRepo(ctx.db)
    items = repo.list_items(project_id)
    if not items:
        seed_items(ctx, project_id)
        items = repo.list_items(project_id)

    by_key = {item["algorithm_key"]: item for item in items}
    computed = 0
    skipped: list[str] = []
    failed: list[dict] = []
    for algo in list_algorithms():
        item = by_key.get(algo.key)
        if item is None:
            continue
        if item["status"] in ("confirmed", "computed"):
            skipped.append(algo.key)
            continue
        try:
            compute_item(ctx, project_id, item["id"])
            computed += 1
        except CalcError as exc:
            failed.append({"key": algo.key, "code": exc.code, "message": exc.message})
    return {"computed": computed, "skipped": skipped, "failed": failed}


def item_view(repo: CalcRepo, item: dict) -> dict:
    """计算项 + 最新结果 + 算法元信息（前端一次拿全）。"""
    algo = get_algorithm(item["algorithm_key"])
    run = repo.latest_run(item["id"])
    symbolic = engine.to_latex(engine.parse_expr(algo.expr)) if algo.expr else ""
    return {
        "id": item["id"],
        "algorithm_key": algo.key,
        "title": item["title"],
        "order_index": item["order_index"],
        "status": item["status"],
        "note": item["note"],
        "confirmed_by": item.get("confirmed_by"),
        "confirmed_at": item.get("confirmed_at"),
        "unit": algo.unit,
        "source": algo.source,
        "algorithm_status": algo.status,
        "latex_symbolic": symbolic,
        "inputs_spec": [
            {"name": spec.name, "label": spec.label, "unit": spec.unit,
             "default": spec.default, "note": spec.note}
            for spec in algo.params
        ],
        "depends_on": list(algo.depends_on),
        "inputs": json.loads(item["inputs_json"] or "{}"),
        "run": None if run is None else {
            "id": run["id"],
            "version": run["version"],
            "value": run["value"],
            "unit": run["unit"],
            "substituted": run["substituted"],
            "latex": run["latex"],
            "latex_symbolic": run["latex_symbolic"],
            "checks": json.loads(run["checks_json"] or "[]"),
            "passed": bool(run["passed"]),
            "inputs": json.loads(run["inputs_json"] or "{}"),
            "created_at": run["created_at"],
        },
    }


def list_views(ctx: AppContext, project_id: str) -> list[dict]:
    repo = CalcRepo(ctx.db)
    return [item_view(repo, item) for item in repo.list_items(project_id)]
