"""切片 8：eval_params.py 骨架测试（docs/m2-design.md §9.6；裁决 4/5/7）。

子进程用 `-I` 隔离 + 两侧钉 UTF-8（与 test_eval_script 同型）；
score 纯函数进程内直测（importlib 加载脚本模块）。
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "eval_params", ROOT / "scripts" / "eval_params.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts" / "eval_params.py"),
         *args],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=120,
        cwd=cwd)


def _annotations(tmp_path, pid, items=None):
    p = tmp_path / "params_eval.json"
    p.write_text(json.dumps({
        "project_id": pid,
        "items": items if items is not None else [
            {"name": "工期", "value": "90", "unit": "天"}]}, ensure_ascii=False),
        encoding="utf-8")
    return str(p)


# ── 子进程：参数校验与空跑（裁决 7）──────────────────


def test_invalid_mode_exit_2():
    r = _run(["--project", "x", "--mode", "bogus"])
    assert r.returncode == 2
    assert "mode" in r.stdout


def test_todo_annotations_exit_0_no_model():
    r = _run(["--project", "x", "--mode", "ranked,agentic"])
    assert r.returncode == 0, r.stderr
    assert "标注" in r.stdout and "TODO" in r.stdout


def test_project_not_found_exit_2(tmp_path):
    ann = _annotations(tmp_path, "nope")
    r = _run(["--project", "nope", "--data-dir", str(tmp_path / "empty"),
              "--annotations", ann])
    assert r.returncode == 2
    assert "项目不存在" in r.stdout


def test_annotation_project_mismatch_exit_2(tmp_path):
    ann = _annotations(tmp_path, "other")
    r = _run(["--project", "x", "--annotations", ann])
    assert r.returncode == 2
    assert "不一致" in r.stdout


def test_missing_key_exit_2(tmp_path):
    from solution_writer.db import init_db
    from solution_writer.repositories.projects import ProjectRepo
    data_dir = tmp_path / "data"
    pid = ProjectRepo(init_db(data_dir / "solution_writer.db")).create("P")["id"]
    ann = _annotations(tmp_path, pid)
    # cwd 离开仓库根：Settings 默认读 cwd/.env，避免开发者真实 key 泄入
    r = _run(["--project", pid, "--data-dir", str(data_dir), "--annotations", ann],
             cwd=tmp_path)
    assert r.returncode == 2
    assert "DASHSCOPE_API_KEY" in r.stdout


def test_placeholder_annotations_file_committed():
    # Minor-9：标注表入库（scripts/ 下，非 gitignore 的 test_data/）
    data = json.loads((ROOT / "scripts" / "params_eval.json").read_text(encoding="utf-8"))
    assert "project_id" in data and isinstance(data["items"], list)
    assert data["items"]                       # 占位非空


# ── score 纯函数（裁决 4/5）──────────────────────────


@pytest.fixture(scope="module")
def mod():
    return _load_module()


def _item(name, value):
    return {"canonical_name": name, "value": value}


def test_score_perfect_match(mod):
    s = mod.score([_item("工期", "90")], [{"name": "工期", "value": "90"}])
    assert s["precision"] == s["recall"] == s["f1"] == 1.0
    assert s["tp"] == [("工期", "90")] and s["fp"] == [] and s["fn"] == []


def test_score_miss_and_extra(mod):
    s = mod.score([_item("工期", "90"), _item("带宽", "10")],
                  [{"name": "工期", "value": "90"}, {"name": "预算", "value": "500"}])
    assert s["precision"] == s["recall"] == 0.5
    assert s["f1"] == pytest.approx(0.5)
    assert s["fn"] == [("预算", "500")] and s["fp"] == [("带宽", "10")]


def test_score_normalizes_fullwidth_and_whitespace(mod):
    s = mod.score([_item("工期", "90")], [{"name": " 工期 ", "value": "９０"}])
    assert s["recall"] == 1.0                  # NFKC 全角转半角 + 去空白


def test_score_empty_no_division_by_zero(mod):
    s = mod.score([], [{"name": "工期", "value": "90"}])
    assert s["precision"] == s["recall"] == s["f1"] == 0.0
    s2 = mod.score([_item("工期", "90")], [])
    assert s2["precision"] == s2["recall"] == 0.0


def test_score_conflict_groups_kept_multi(mod):
    expected = [{"name": "工期", "value": "90"}, {"name": "工期", "value": "120"},
                {"name": "预算", "value": "500"}]
    both = mod.score([_item("工期", "90"), _item("工期", "120")], expected)
    assert both["conflicts"] == [
        {"name": "工期", "expected_values": ["120", "90"], "kept_multi": True}]
    one = mod.score([_item("工期", "90")], expected)
    assert one["conflicts"][0]["kept_multi"] is False


# ── 审查修复：空标注、在途拦截、失败路径清理（裁决 3）────


def test_is_todo_treats_empty_items_as_not_ready(mod):
    """空 items 同样是标注未就绪：否则会用空标注真实调模型、指标恒 0。"""
    assert mod._is_todo({"project_id": "p", "items": []}) is True
    assert mod._is_todo({"project_id": "p", "items": [
        {"name": "工期", "value": "90"}]}) is False


def _prepared_db(tmp_path):
    from solution_writer.db import init_db
    from solution_writer.repositories.projects import ProjectRepo
    data_dir = tmp_path / "data"
    db_path = data_dir / "solution_writer.db"
    db = init_db(db_path)
    return db, data_dir, db_path, ProjectRepo(db).create("P")["id"]


def test_run_mode_busy_returns_error_not_typeerror(tmp_path, mod):
    """副本残留 running 行时给出可读错误，而不是 run["id"] 抛 TypeError。"""
    from solution_writer.repositories.runs import RunsRepo
    db, data_dir, db_path, pid = _prepared_db(tmp_path)
    RunsRepo(db).try_create(pid, "params_extract")      # 保持 running 状态
    r = mod._run_mode(db_path, data_dir, pid, "ranked", [])
    assert r["mode"] == "ranked" and r["error"] == "project_busy"


def test_run_mode_exception_closes_db_and_cleans_tmp(tmp_path, mod, monkeypatch):
    """异常路径也关闭副本连接，否则 Windows 上临时目录删不掉（静默残留）。"""
    _db, data_dir, db_path, pid = _prepared_db(tmp_path)
    eval_tmp = tmp_path / "eval_tmp"

    def fake_mkdtemp(prefix=""):
        eval_tmp.mkdir(parents=True, exist_ok=True)
        return str(eval_tmp)

    async def boom(ctx, project_id, run_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(mod.tempfile, "mkdtemp", fake_mkdtemp)
    monkeypatch.setattr(mod, "run_params_extract", boom)
    with pytest.raises(RuntimeError):
        mod._run_mode(db_path, data_dir, pid, "ranked", [])
    assert not eval_tmp.exists()
