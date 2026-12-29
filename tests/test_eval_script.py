"""评测脚本空跑测试（验收 4：空语料不出错）。"""
import json
import subprocess
import sys
from pathlib import Path


def test_eval_script_runs_on_empty_corpus(tmp_path):
    r = subprocess.run(
        [sys.executable, "-I", "scripts/eval_retrieval.py",
         "--data-dir", str(tmp_path / "empty"), "--queries", "scripts/queries.json"],
        check=False,
        capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0" in r.stdout                                   # 空语料 → 0 条评估


def test_queries_json_has_30_todos_grouped():
    # 脚手架结构：30 条（term/short/model 各 10），占位 TODO 不污染指标
    queries = json.loads(Path("scripts/queries.json").read_text(encoding="utf-8"))
    assert len(queries) == 30
    kinds = [q["kind"] for q in queries]
    assert kinds.count("term") == 10
    assert kinds.count("short") == 10
    assert kinds.count("model") == 10
    assert all(q["id"] == f"q{i + 1:02d}" for i, q in enumerate(queries))
    assert all(q["query"].startswith("TODO:") for q in queries)


def test_eval_skips_todo_entries_and_reports(make_app):
    # 审查重点 1：占位条目 skipped、不除零、退出 0、输出标注进度
    from solution_writer.repositories.projects import ProjectRepo
    from tests.fakes import FakeProvider, make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    ProjectRepo(app.state.db).create("P")   # 有项目（TODO 跳过后 0 条评估）
    r = subprocess.run(
        [sys.executable, "-I", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.settings.data_dir),
         "--queries", "scripts/queries.json"],
        check=False, capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0/30" in r.stdout                                # 标注进度提示
