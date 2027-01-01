"""参数抽取 A/B 评测骨架（docs/m2-design.md §9.6；2027-01-01 裁决：真实跑数暂缓）。

对同一项目在临时库副本上分别以 ranked/agentic/both 跑抽取（清场后重抽，
不污染生产库），按 (归一化 name, 归一化 value) 计 precision/recall/F1，
冲突样本单独统计是否保留多值。达标线为建议值（recall≥0.80 / precision≥0.70），
标注就绪后的实测才具决策效力；默认模式切换（D28）须另行裁决。

用法：uv run python scripts/eval_params.py --project <pid> --mode ranked,agentic
标注：scripts/params_eval.json（入库，Minor-9）；操作见 scripts/README_EVAL.md。
"""

import argparse
import asyncio
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solution_writer.agents.models import build_model
from solution_writer.app_context import AppContext
from solution_writer.config import Settings
from solution_writer.db import init_db
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.params import normalize_name, run_params_extract

MODES = ("ranked", "agentic", "both")
THRESHOLDS = {"recall": 0.80, "precision": 0.70}   # 建议值，实测后回填（§9.6）


def score(extracted: list[dict], expected: list[dict]) -> dict:
    """集合语义 P/R/F1（裁决 4）：键 = (normalize_name(name), normalize_name(value))。

    冲突组（裁决 5）：标注同归一化名 ≥2 个不同值；逐组看抽取是否保留 ≥2 值。
    """
    exp = {(normalize_name(str(i["name"])), normalize_name(str(i["value"])))
           for i in expected}
    got = {(normalize_name(str(i["canonical_name"])), normalize_name(str(i["value"])))
           for i in extracted}
    tp, fp, fn = sorted(exp & got), sorted(got - exp), sorted(exp - got)
    p = len(tp) / len(got) if got else 0.0
    r = len(tp) / len(exp) if exp else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    exp_by_name: dict[str, set] = {}
    for n, v in exp:
        exp_by_name.setdefault(n, set()).add(v)
    got_by_name: dict[str, set] = {}
    for n, v in got:
        got_by_name.setdefault(n, set()).add(v)
    conflicts = [{"name": n, "expected_values": sorted(vals),
                  "kept_multi": len(got_by_name.get(n, set())) >= 2}
                 for n, vals in sorted(exp_by_name.items()) if len(vals) >= 2]
    return {"precision": p, "recall": r, "f1": f1,
            "tp": tp, "fp": fp, "fn": fn, "conflicts": conflicts}


def _is_todo(annotations: dict) -> bool:
    if str(annotations.get("project_id", "")).startswith("TODO:"):
        return True
    items = annotations.get("items") or []
    if not items:                       # 空标注同样视为未就绪：否则会空跑模型
        return True
    return any(str(i.get(k, "")).startswith("TODO:")
               for i in items for k in ("name", "value"))


#: 模式级失败的补充说明（error 为 run 的 error_code 或脚本自判码）
_MODE_ERROR_HINTS = {
    "project_busy": "（该项目有在途抽取任务：等其结束，或服务启动恢复后重跑）",
}


def _run_mode(db_path: Path, data_dir: Path, pid: str, mode: str,
              expected: list[dict]) -> dict:
    """单模式：backup 副本 → 清场 → 抽取 → score（裁决 3，临时目录用后即清）。"""
    tmp = Path(tempfile.mkdtemp(prefix="eval_params_"))
    db = None
    try:
        copy_path = tmp / "solution_writer.db"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(copy_path)
        src.backup(dst)
        src.close()
        dst.close()
        db = init_db(copy_path)
        ParamsRepo(db).delete_by_project(pid)
        settings = Settings(data_dir=data_dir, param_retrieval=mode)
        ctx = AppContext(db=db, settings=settings,
                         parser_provider_factory=lambda: None,
                         model_factory=lambda purpose: build_model(settings, purpose))
        run = RunsRepo(db).try_create(pid, "params_extract")
        if run is None:     # 副本残留 running 行（副本不跑 lifespan 启动恢复）
            return {"mode": mode, "error": "project_busy",
                    "elapsed_s": 0.0, "model": None}
        t0 = time.monotonic()
        asyncio.run(run_params_extract(ctx, pid, run["id"]))
        elapsed = round(time.monotonic() - t0, 2)
        run = RunsRepo(db).get(run["id"])
        model = run["model"] or settings.model
        if run["status"] != "succeeded":
            return {"mode": mode, "error": run["error_code"],
                    "elapsed_s": elapsed, "model": model}
        extracted = ParamsRepo(db).list_by_project(pid)
        result = score(extracted, expected)
        result.update({"mode": mode, "elapsed_s": elapsed, "model": model,
                       "extracted_count": len(extracted)})
        return result
    finally:
        if db is not None:
            db.conn().close()      # Windows：关闭主线程连接后方可删临时库
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="参数抽取 A/B 评测（§9.6 骨架）")
    parser.add_argument("--project", required=True)
    parser.add_argument("--mode", default="ranked",
                        help="逗号分隔：ranked / agentic / both")
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--annotations", default="scripts/params_eval.json")
    parser.add_argument("--output", default="test_data/params_eval_result.json")
    args = parser.parse_args()

    modes = [m.strip() for m in args.mode.split(",") if m.strip()]
    bad = [m for m in modes if m not in MODES]
    if not modes or bad:
        print(f"非法 mode: {bad or args.mode}，允许值：{list(MODES)}（逗号分隔）")
        return 2
    annotations = json.loads(Path(args.annotations).read_text(encoding="utf-8"))
    if _is_todo(annotations):
        print("标注未完成（params_eval.json 含 TODO 占位）——按 scripts/README_EVAL.md "
              "替换后重跑；本次不调模型")
        return 0
    if annotations.get("project_id") != args.project:
        print(f"标注 project_id（{annotations.get('project_id')}）与 "
              f"--project（{args.project}）不一致")
        return 2
    expected = annotations.get("items", [])
    data_dir = Path(args.data_dir)
    db_path = data_dir / "solution_writer.db"
    db = init_db(db_path)
    if ProjectRepo(db).get(args.project) is None:
        print(f"项目不存在: {args.project}")
        return 2
    if not Settings(data_dir=data_dir).dashscope_api_key:
        print("DASHSCOPE_API_KEY 未配置：抽取评测需要模型调用")
        return 2

    results = [_run_mode(db_path, data_dir, args.project, m, expected) for m in modes]
    print(f"项目 {args.project}｜标注 {len(expected)} 条｜模式 {modes}\n")
    for r in results:
        if "error" in r:
            hint = _MODE_ERROR_HINTS.get(r["error"], "")
            print(f"[{r['mode']}] 抽取失败: {r['error']}{hint}"
                  f"（{r['elapsed_s']}s）")
            continue
        pr = "PASS" if r["precision"] >= THRESHOLDS["precision"] else "FAIL"
        rc = "PASS" if r["recall"] >= THRESHOLDS["recall"] else "FAIL"
        print(f"[{r['mode']}] precision {r['precision']:.0%} ({pr}) / "
              f"recall {r['recall']:.0%} ({rc}) / F1 {r['f1']:.2f}"
              f"｜{r['elapsed_s']}s｜{r['model']}")
        for c in r["conflicts"]:
            print(f"    冲突组 {c['name']}: 期望 {c['expected_values']} → "
                  f"保留多值 {'是' if c['kept_multi'] else '否'}")
        if r["fn"]:
            print(f"    漏抽: {r['fn']}")
        if r["fp"]:
            print(f"    误抽: {r['fp']}")
    out = {"project_id": args.project, "thresholds": THRESHOLDS,
           "note": "达标线为建议值，标注就绪后的实测才具决策效力（§9.6）",
           "modes": results}
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(f"\n明细已写入 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())