"""评测脚本空跑测试（验收 4：空语料不出错）。"""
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
