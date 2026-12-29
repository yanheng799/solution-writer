"""检索评测脚本骨架（docs/m1-design.md §9.4，M1-3 交付可空跑版）。

对 data 目录内的已入库语料逐条跑 queries.json，输出逐条命中与 §9.4 三指标
（top-5 命中率 / 参数溯源 top-3 命中率 / 短词回退命中率）并对照达标线
80%/90%/70% 标注。只读库，不写任何数据。

用法：uv run python scripts/eval_retrieval.py [--data-dir ./data] [--queries scripts/queries.json]
真实 30 条查询集与语料标注由 M1 验收阶段补充（当前 queries.json 为 3 条样例占位）。
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solution_writer.db import init_db
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.search import search_project

THRESHOLDS = {"top5": 0.80, "top3": 0.90, "short": 0.70}


def _hit_at(hits: list[dict], q: dict, k: int) -> bool:
    """期望块（expect_file+expect_heading 章节内任意块）出现在前 k 名即命中。"""
    for h in hits[:k]:
        if h["original_filename"] == q["expect_file"] and h["heading_path"] == q["expect_heading"]:
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="FTS5 ranked 检索评测（§9.4）")
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--queries", default="scripts/queries.json")
    args = parser.parse_args()

    queries = json.loads(Path(args.queries).read_text(encoding="utf-8"))
    valid_kinds = {"term", "short", "model"}
    bad = [q["id"] for q in queries if q.get("kind") not in valid_kinds]
    if bad:
        print(f"queries.json 存在非法 kind（{bad}），允许值：{sorted(valid_kinds)}")
        return 2
    def _is_todo(q: dict) -> bool:
        return any(str(q.get(k, "")).startswith("TODO:")
                   for k in ("query", "expect_file", "expect_heading"))

    todo = [q for q in queries if _is_todo(q)]
    active = [q for q in queries if not _is_todo(q)]

    db = init_db(Path(args.data_dir) / "solution_writer.db")
    projects = ProjectRepo(db).list()
    if not projects:
        print(f"语料为空，评估 0 条查询（标注 {len(active)}/{len(queries)} 完成，"
              f"占位 {len(todo)} 条跳过）")
        return 0
    if not active:
        print(f"标注 {len(active)}/{len(queries)} 完成，占位 {len(todo)} 条跳过"
              "——请按 scripts/README_EVAL.md 替换 queries.json 中的 TODO 后重跑")
        return 0

    results = []
    for pid_row in projects:
        pid = pid_row["id"]
        for q in active:
            hits = search_project(db, pid, q["query"], top_k=5,
                                  category=None)
            results.append({
                "query": q, "hits": hits,
                "top5": _hit_at(hits, q, 5), "top3": _hit_at(hits, q, 3),
            })

    # 指标口径（裁决 4）：top-5/top-3 分母不含 short（短词走 LIKE 无 bm25，
    # ranked 命中与短词回退是两个独立口径——§9.4 三指标各自独立评测）
    ranked = [r for r in results if r["query"].get("kind") != "short"]
    short = [r for r in results if r["query"].get("kind") == "short"]
    m_top5 = (sum(1 for r in ranked if r["top5"]) / len(ranked)) if ranked else 0.0
    m_top3 = (sum(1 for r in ranked if r["top3"]) / len(ranked)) if ranked else 0.0
    m_short = (sum(1 for r in short if r["top5"]) / len(short)) if short else 0.0
    n = len(results)

    print(f"标注 {len(active)}/{len(queries)} 完成（占位 {len(todo)} 条跳过），"
          f"评估 {n} 条查询（{len(projects)} 个项目）\n")
    for r in results:
        mark = "PASS" if r["top5"] else "MISS"
        print(f"[{mark}] {r['query']['id']} {r['query']['query']!r} → "
              f"{len(r['hits'])} hits, top 命中 {r['query']['expect_heading'] or '?'}")
        if not r["top5"] and r["hits"]:
            actual = " | ".join(
                f"{h['original_filename']} > {h['heading_path']}" for h in r["hits"][:3])
            print(f"       实际 top-3：{actual}（若标注有误请按此修正 expect_file/expect_heading）")
    print(f"\n指标（达标线：top-5 ≥{THRESHOLDS['top5']:.0%} / "
          f"top-3 ≥{THRESHOLDS['top3']:.0%} / 短词 ≥{THRESHOLDS['short']:.0%}）:")
    p5 = m_top5 >= THRESHOLDS["top5"]
    p3 = m_top3 >= THRESHOLDS["top3"]
    ps = m_short >= THRESHOLDS["short"]
    print(f"  top-5 命中率      {m_top5:.0%}  {'PASS' if p5 else 'FAIL'}")
    print(f"  参数溯源 top-3    {m_top3:.0%}  {'PASS' if p3 else 'FAIL'}")
    print(f"  短词回退命中率    {m_short:.0%}  {'PASS' if ps else 'FAIL'}")
    if todo:
        print(f"\n标注未完成（{len(active)}/{len(queries)}），以上指标不具决策效力"
              "——替换全部 TODO 占位后重跑再下结论")
    elif p5 and p3 and ps:
        print("\n结论：三项达标，可关闭 roadmap 待定 #3（jieba 不迁移）")
    else:
        print("\n结论：存在不达标项，建议执行 §9.3 jieba 迁移后重跑"
              "（001_jieba.sql：chunks 加 text_tokenized 列 + unicode61 重建 FTS + 双侧分词）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
