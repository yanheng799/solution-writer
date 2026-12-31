"""评测脚本空跑测试（验收 4：空语料不出错）。

子进程用 `-I` 隔离（忽略 PYTHONUTF8 等环境变量），故两侧显式钉 UTF-8：
子进程加 `-X utf8`，父进程解码加 `encoding="utf-8"`——否则中文输出按 locale 编解码不一致，
stdout 解码失败为 None。
"""
import json
import subprocess
import sys
from pathlib import Path


def test_eval_script_runs_on_empty_corpus(tmp_path):
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "scripts/eval_retrieval.py",
         "--data-dir", str(tmp_path / "empty"), "--queries", "scripts/queries.json"],
        check=False,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0" in r.stdout                                   # 空语料 → 0 条评估


def test_queries_json_has_30_grouped_annotations():
    # 查询集结构：30 条（term/short/model 各 10），且已全部完成真实标注（无 TODO 占位）
    queries = json.loads(Path("scripts/queries.json").read_text(encoding="utf-8"))
    assert len(queries) == 30
    kinds = [q["kind"] for q in queries]
    assert kinds.count("term") == 10
    assert kinds.count("short") == 10
    assert kinds.count("model") == 10
    assert all(q["id"] == f"q{i + 1:02d}" for i, q in enumerate(queries))
    for q in queries:
        for field in ("query", "expect_file", "expect_heading"):
            assert q[field] and not q[field].startswith("TODO:"), (q["id"], field)


def test_eval_skips_todo_entries_and_reports(make_app):
    # 审查重点 1：占位条目 skipped、不除零、退出 0、输出标注进度
    from solution_writer.repositories.projects import ProjectRepo
    from tests.fakes import FakeProvider, make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    ProjectRepo(app.state.ctx.db).create("P")   # 有项目（TODO 跳过后 0 条评估）
    todo_file = app.state.ctx.settings.data_dir / "q_todo.json"
    todo_file.write_text(json.dumps([
        {"id": f"q{i + 1:02d}", "kind": ("term", "short", "model")[i % 3],
         "query": f"TODO: 占位 #{i + 1}", "expect_file": "TODO: 文件",
         "expect_heading": "TODO: 章节"} for i in range(30)
    ], ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.ctx.settings.data_dir),
         "--queries", str(todo_file)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0/30" in r.stdout                                # 标注进度提示


def test_conclusion_gated_on_annotation_complete(make_app):
    # 审查修复 Important-2：部分标注时决策结论不出现（防误导 jieba 决策）
    from solution_writer.repositories.projects import ProjectRepo
    from tests.fakes import FakeProvider, make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    ProjectRepo(app.state.ctx.db).create("P")
    # 写一份只有 1 条已标注的 queries（其余 TODO）
    qfile = app.state.ctx.settings.data_dir / "q.json"
    import json as _json
    _json.dump([
        {"id": "q01", "kind": "term", "query": "核心交换机",
         "expect_file": "需求书.pdf", "expect_heading": "标题"},
        {"id": "q02", "kind": "short", "query": "TODO: 两字词 #2",
         "expect_file": "TODO:", "expect_heading": "TODO:"},
    ], qfile.open("w", encoding="utf-8"), ensure_ascii=False)
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.ctx.settings.data_dir), "--queries", str(qfile)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "结论：" not in r.stdout                            # 部分标注不给结论
    assert "标注未完成" in r.stdout


def test_todo_in_expect_fields_also_skipped(make_app):
    # 审查修复 Important-3：query 已填但 expect_file/expect_heading 仍 TODO → 跳过
    from solution_writer.repositories.projects import ProjectRepo
    from tests.fakes import FakeProvider, make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    ProjectRepo(app.state.ctx.db).create("P")
    qfile = app.state.ctx.settings.data_dir / "q.json"
    import json as _json
    _json.dump([
        {"id": "q01", "kind": "term", "query": "核心交换机",
         "expect_file": "TODO: 语料文件名", "expect_heading": "标题"},
    ], qfile.open("w", encoding="utf-8"), ensure_ascii=False)
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.ctx.settings.data_dir), "--queries", str(qfile)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0/1" in r.stdout                                   # expect 占位 → 视为未标注


def test_metric_scope_short_excluded_from_ranked(make_app):
    # 审查修复 Important-5：指标口径——top-5/top-3 分母不含 short（裁决 4），
    # short 单独算短词指标。构造 2 ranked（1 命中 1 未命中）+ 1 short（命中）：
    # top-5 必须 = 1/2（若 short 计入分母则 1/3，测试失败）
    from solution_writer.repositories.projects import ProjectRepo
    from tests.fakes import FakeProvider, make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机 S12700E 带宽充足内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.ctx.db).create("P")["id"]
    # 直接入库一个文件+块（不经解析，精确控制 heading_path）
    from solution_writer.db import new_id
    from solution_writer.repositories.chunks import ChunkRepo
    from solution_writer.repositories.files import FileRepo
    from solution_writer.services.search import search_project
    from tests.fakes import FakeProvider, make_parsed_zip
    fid = FileRepo(app.state.ctx.db).create(file_id=new_id(), project_id=pid,
                                        category="project_material",
                                        original_filename="需求书.pdf",
                                        stored_path="/x", file_size=1,
                                        mime_type="application/pdf")["id"]
    ChunkRepo(app.state.ctx.db).bulk_insert(pid, fid, [
        {"chunk_index": 0, "heading_path": "标题", "text": "核心交换机 S12700E 带宽充足内容成块。",
         "page_numbers": "", "char_start": 0, "char_end": 0}])
    assert search_project(app.state.ctx.db, pid, "核心交换机")[0]["heading_path"] == "标题"
    qfile = app.state.ctx.settings.data_dir / "q.json"
    import json as _json
    _json.dump([
        {"id": "q01", "kind": "term", "query": "核心交换机",
         "expect_file": "需求书.pdf", "expect_heading": "标题"},          # 命中
        {"id": "q02", "kind": "model", "query": "不存在的型号XX",
         "expect_file": "需求书.pdf", "expect_heading": "标题"},          # 未命中
        {"id": "q03", "kind": "short", "query": "带宽",
         "expect_file": "需求书.pdf", "expect_heading": "标题"},          # short 命中
    ], qfile.open("w", encoding="utf-8"), ensure_ascii=False)
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.ctx.settings.data_dir), "--queries", str(qfile)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    out = r.stdout
    # 口径钉住：top-5 分母不含 short → 1/2；短词独立 1/1
    top5_line = next(ln for ln in out.splitlines() if "top-5 命中率" in ln)
    short_line = next(ln for ln in out.splitlines() if "短词回退命中率" in ln)
    assert "50%" in top5_line, top5_line
    assert "100%" in short_line, short_line
