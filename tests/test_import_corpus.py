"""语料导入脚本测试（真实 uvicorn 随机端口 + 白名单跳过 + API 失败呈现）。"""
import subprocess
import sys
import threading
import time
from pathlib import Path


def _make_corpus(tmp_path) -> Path:
    d = tmp_path / "corpus"
    d.mkdir()
    (d / "需求书.pdf").write_bytes(b"%PDF-1.4 fake")
    (d / "说明书.docx").write_bytes(b"PK fake docx")
    (d / "readme.md").write_text("# 不应上传", encoding="utf-8")  # 后缀白名单外 → 跳过
    return d


def test_import_reports_success_and_skips(tmp_path):
    """真实 app + uvicorn 随机端口：上传成功清单 + 白名单外跳过 + 退出 0。"""
    import urllib.request

    from solution_writer.config import Settings
    from solution_writer.main import create_app
    from tests.fakes import FakeProvider, make_parsed_zip

    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    settings = Settings(data_dir=tmp_path / "data", _env_file=None,
                        mineru_api_token="tok", poll_base_interval=0.01)
    app = create_app(settings, parser_provider_factory=lambda: fake)

    import uvicorn
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not server.started:
        time.sleep(0.05)
    if not server.started:
        raise AssertionError("uvicorn 未启动")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        # 预检：服务真实可达（urllib 轻量探测）
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
            assert resp.status == 200

        corpus = _make_corpus(tmp_path)
        r = subprocess.run(
            [sys.executable, "-I", "scripts/import_corpus.py",
             "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
             "--category", "project_material", "--poll-timeout", "5",
             "--poll-interval", "0.05", str(corpus)],
            check=False, capture_output=True, text=True, timeout=60,
            cwd=Path(__file__).resolve().parents[1],
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "需求书.pdf" in r.stdout and "说明书.docx" in r.stdout
    assert "completed" in r.stdout
    assert "readme.md" in r.stdout and "跳过" in r.stdout   # 白名单外


def test_import_api_error_reported_nonzero(tmp_path):
    # 审查重点 2：API 不可达 → 逐文件失败报告 + 退出非 0，不静默吞
    corpus = _make_corpus(tmp_path)
    r = subprocess.run(
        [sys.executable, "-I", "scripts/import_corpus.py",
         "--api", "http://127.0.0.1:1", "--project", "评测语料",
         "--category", "project_material", "--poll-timeout", "0.2",
         "--poll-interval", "0.02", str(corpus)],
        check=False, capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode != 0
    assert "失败" in r.stdout or "失败" in r.stderr
