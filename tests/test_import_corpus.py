"""语料导入脚本测试（真实 uvicorn 随机端口 + 白名单跳过 + API 失败呈现）。

子进程用 `-I` 隔离（忽略 PYTHONUTF8 等环境变量），故两侧显式钉 UTF-8：
子进程加 `-X utf8`，父进程解码加 `encoding="utf-8"`——否则中文输出按 locale 编解码不一致，
stdout 解码失败为 None。
"""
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
            [sys.executable, "-I", "-X", "utf8", "scripts/import_corpus.py",
             "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
             "--category", "project_material", "--poll-timeout", "5",
             "--poll-interval", "0.05", str(corpus)],
            check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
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
        [sys.executable, "-I", "-X", "utf8", "scripts/import_corpus.py",
         "--api", "http://127.0.0.1:1", "--project", "评测语料",
         "--category", "project_material", "--poll-timeout", "0.2",
         "--poll-interval", "0.02", str(corpus)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode != 0
    assert "失败" in r.stdout or "失败" in r.stderr


def test_import_poll_timeout_reports_once_and_continues(tmp_path):
    # 审查修复 Important-1/4：轮询超时 → 单条失败行（不双重计数）、其余文件继续处理
    from solution_writer.config import Settings
    from solution_writer.main import create_app
    from solution_writer.parser.base import ProviderState
    from tests.fakes import FakeProvider

    # poll 永不终态 → 强制超时分支
    fake = FakeProvider(poll_states=[(ProviderState.QUEUED, "uploading")])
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
    port = server.servers[0].sockets[0].getsockname()[1]

    d = tmp_path / "corpus2"
    d.mkdir()
    (d / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (d / "b.pdf").write_bytes(b"%PDF-1.4 b")
    try:
        r = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "scripts/import_corpus.py",
             "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
             "--category", "project_material", "--poll-timeout", "0.2",
             "--poll-interval", "0.05", str(d)],
            check=False, capture_output=True, text=True, encoding="utf-8", timeout=60,
            cwd=Path(__file__).resolve().parents[1],
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    assert r.returncode != 0
    assert r.stdout.count("轮询超时") == 2                        # 两文件各一条（唯一失败行）
    assert "汇总：成功 0 / 失败 2 / 跳过 0" in r.stdout          # 双重计数会是 4


def _wait_until_polling(port: int, timeout: float = 120.0) -> None:
    """确定性同步点：等服务侧出现非终态文件（脚本已上传并在轮询）再关停。

    不能用固定秒数计时关机：脚本冷启动（导入 fastapi/pydantic）在 Windows 上
    实测 >7s，固定 3s 会让脚本连首个请求都发不出（现象是「API 不可达」而非
    「轮询查询异常」）。
    """
    import json
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/projects", timeout=2) as r:
                projects = json.loads(r.read())["items"]
            if projects:
                pid = projects[0]["id"]
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/projects/{pid}/files", timeout=2) as r:
                    files = json.loads(r.read())["items"]
                if files and files[0]["parse_status"] not in ("completed", "failed"):
                    return
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.05)
    raise AssertionError(f"{timeout:.0f}s 内未观察到非终态文件（脚本未进入轮询）")


def test_import_poll_exception_single_report(tmp_path):
    # 审查修复 Important-1：轮询异常路径单条失败行（break 曾落入后续 if 双重计数）
    from solution_writer.config import Settings
    from solution_writer.main import create_app
    from solution_writer.parser.base import ProviderState
    from tests.fakes import FakeProvider

    # poll 永不终态：脚本在轮询循环中遭遇服务关停（异常路径）
    fake = FakeProvider(poll_states=[(ProviderState.QUEUED, "uploading")])
    settings = Settings(data_dir=tmp_path / "data", _env_file=None,
                        mineru_api_token="tok", poll_base_interval=0.05)
    app = create_app(settings, parser_provider_factory=lambda: fake)

    import uvicorn
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not server.started:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]

    d = tmp_path / "corpus3"
    d.mkdir()
    (d / "a.pdf").write_bytes(b"%PDF-1.4 a")
    proc = subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", "scripts/import_corpus.py",
         "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
         "--category", "project_material", "--poll-timeout", "5",
         "--poll-interval", "0.05", str(d)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", cwd=Path(__file__).resolve().parents[1],
    )
    try:
        # 上传后关停服务 → 轮询 get 连接失败 → 异常路径
        _wait_until_polling(port)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    r_out, r_err = proc.communicate(timeout=120)

    assert proc.returncode != 0, (r_out, r_err)
    assert r_out.count("轮询查询异常") == 1                 # 单条（旧代码后跟「解析失败」双条）
    assert r_out.count("解析失败") == 0                     # 不再误标
    assert "汇总：成功 0 / 失败 1 / 跳过 0" in r_out
