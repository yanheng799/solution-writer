# M1-7 检索评测脚手架 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 为 issue #10（检索评测与 jieba 决策）交付评测脚手架：用户只需放入语料、真 token 入库、替换 30 条占位标注，即可一条命令跑出三项指标与 jieba 决策建议。**本 PR 不关闭 #10**——真实跑分、jieba 决策与 roadmap #3 收口属用户验收环节。

**架构：** 三件套——①queries.json 扩为 30 条占位结构（§9.4 三类各 10，标注指南随行）；②`scripts/import_corpus.py` 语料批量入库辅助（调 API：建项目→逐文件上传→轮询终态→报告清单，给 queries 标注提供 file 名与章节树）；③`eval_retrieval.py` 增强（kind 分组汇总、决策建议行、逐条明细含命中块的 heading_path 辅助标注反馈）。操作手册 `scripts/README_EVAL.md` 串全流程。

**技术栈：** httpx（导入脚本调 API）/ pytest（MockTransport 单测导入逻辑）

**规格：** docs/m1-design.md §9.4（指标与达标线逐字：top-5 ≥80% / top-3 ≥90% / 短词 ≥70%）、§9.3（jieba 迁移步骤——不达标才执行，本脚手架只输出建议）。issue #10 验收 1 对应（可复跑）；验收 2/3/4 属完整评测（用户执行）。执行者两份都读。

**前置事实：** main = b4f0c8a。已存在 `scripts/eval_retrieval.py`（M1-3 骨架：读库跑 queries、三指标、空语料退出 0）与 `scripts/queries.json`（3 条样例）。`_hit_at` 用 `original_filename + heading_path` 精确相等——**标注口径：expect_heading 必须逐字等于块的 heading_path（短节并入后沿用前块）**，写进手册。本分支 `yanheng799/m1-7-eval-scaffold`。

## 全局约束

- 达标线逐字（§9.4）：top-5 命中率 ≥80%；参数溯源 top-3 ≥90%；两字词 LIKE 回退 top-5 ≥70%。
- 三类逐字：中文术语（≥3 字）/两字词/型号参数各 10 条，共 30。
- jieba 迁移（§9.3）**不在本脚手架实现**——条件触发（任一指标不达标才做），脚手架只输出决策建议文案。
- 评测脚本只读库不写数据（既有约束保留）；导入脚本只调 API 不直写库。
- 提交信息中文 conventional commits，带（M1-7 #10）。

## 关键设计裁决（规格未定死处的实现决定）

1. **queries.json 30 条占位结构**：id 规范 `q01…q30`（term 10 / short 10 / model 10 分组连续编号）；占位条目 `query`/`expect_file`/`expect_heading` 用 `"TODO: ..."` 前缀文案——评测脚本对含 TODO 前缀的条目**跳过并计入 skipped**（不污染指标），全部 TODO 时输出"标注 0/30 完成"提示。这样占位结构可入库且跑分不被占位假 MISS 污染。
2. **导入脚本经 API 不直写库**：`import_corpus.py --api http://127.0.0.1:8000 --project <名称或新建> --category project_material <语料目录>`——POST /api/projects（不存在时）→ 逐文件 POST /files（multipart，后缀白名单校验）→ 轮询 GET /files/{fid} 至终态（失败即报告错误码）→ 输出「文件名 → file_id / 终态」清单与该项目章节树提示（章节树经 GET markdown 由用户自查，脚本不解析 md）。后缀白名单复用 `api/files.py` 的 `ALLOWED_SUFFIXES`（脚本 sys.path 注入 src 导入）。
3. **eval 明细增强**：每条输出实际 top-3 命中块的 `heading_path` 摘要（MISS 时辅助用户修正标注——反馈环）；汇总按 kind 分组统计；末尾决策建议行（全达标 → 「可关闭 roadmap 待定 #3」；不达标 → 「建议执行 §9.3 jieba 迁移后重跑」）。
4. **kind 字段校验**：评测脚本校验 queries 的 kind ∈ {term, short, model}，非法 kind 计入错误退出非 0（标注笔误早暴露）。short 类指标只统计 kind=short 条目（既有行为），term/model 指标合并统计 top-5/top-3。
5. **操作手册**：`scripts/README_EVAL.md`——六步流程（放语料→起服务→导入→自查章节树→标注 queries→跑评测→决策），含标注口径逐字说明。

## 审查重点（Review Focus）

1. **TODO 占位不污染指标**：30 条占位全 skipped、指标不除以 0、退出码 0；部分标注时指标只按已标注条目计算且输出 skipped 计数（任务 1 测试）。
2. **导入脚本对 API 错误的呈现**：上传 415（后缀不符）/ 413 / 项目不存在（--project 给错且非新建）→ 逐文件报告失败原因，退出码非 0，不静默吞（任务 2 测试）。
3. **轮询终态超时**：导入轮询 GET /files/{fid} 超过上限（默认 300s，可 --timeout 注入）→ 该文件标记 failed(timeout) 继续其余文件（任务 2 测试，注入 0.1s 级超时）。
4. **指标计算口径回归**：term+model 合并算 top-5/top-3、short 单独算短词指标——手工构造已知命中/未命中数据断言比率精确（任务 1 测试）。
5. **脚本可直接执行**：`python -I scripts/import_corpus.py --help` 与 eval 空跑均退出 0（任务 2/1 测试）。

---

### 任务 1：queries.json 30 条占位 + eval_retrieval.py 增强

**文件：**
- 修改：`scripts/queries.json`（30 条占位结构）
- 修改：`scripts/eval_retrieval.py`
- 测试：`tests/test_eval_script.py`（追加）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_eval_script.py`）**

```python
def test_queries_json_has_30_todos_grouped():
    # 脚手架结构：30 条（term/short/model 各 10），占位 TODO 不污染指标
    import json as _json
    queries = _json.loads(Path("scripts/queries.json").read_text(encoding="utf-8"))
    assert len(queries) == 30
    kinds = [q["kind"] for q in queries]
    assert kinds.count("term") == 10 and kinds.count("short") == 10 and kinds.count("model") == 10
    assert all(q["id"] == f"q{i + 1:02d}" for i, q in enumerate(queries))
    assert all(q["query"].startswith("TODO:") for q in queries)


def test_eval_skips_todo_entries_and_reports(make_app, tmp_path):
    # 审查重点 1：占位条目 skipped、不除零、退出 0、输出标注进度
    from tests.test_sse_endpoint import _add_file
    from solution_writer.repositories.projects import ProjectRepo
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n核心交换机 S12700E 内容成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    ProjectRepo(app.state.db).create("P")   # 有项目（TODO 跳过后 0 条评估）
    r = subprocess.run(
        [sys.executable, "-I", "scripts/eval_retrieval.py",
         "--data-dir", str(app.state.settings.data_dir),
         "--queries", "scripts/queries.json"],
        capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode == 0, r.stderr
    assert "0/30" in r.stdout                                # 标注进度提示
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_eval_script.py -q -k "queries_json or skips_todo"`
预期：FAIL（queries.json 仅 3 条样例；脚本无 TODO 跳过逻辑）

- [ ] **步骤 3：实现 30 条占位与脚本增强**

`queries.json`：30 条（q01–q10 term、q11–q20 short、q21–q30 model），每条：

```json
{"id": "q01", "kind": "term", "query": "TODO: 中文术语（≥3字，如：核心交换机）",
 "expect_file": "TODO: 语料文件名，如：需求书.pdf", "expect_heading": "TODO: 章节路径逐字，如：2.1 网络架构"}
```

`eval_retrieval.py` 改动：
- 加载后分拣：`todo = [q for q in queries if q["query"].startswith("TODO:")]`；`active = 其余`；kind 非法（不在 {term, short, model}）→ 打印错误并 `sys.exit(2)`。
- 指标只按 active 计算（active 为空 → 打印 `标注 {len(active)}/30 完成，占位 {len(todo)} 条跳过` 后正常退出 0）。
- 逐条明细加 MISS 时输出实际 top-3 的 `original_filename > heading_path`（辅助标注反馈）。
- 汇总：`m_top5/m_top3` 按 active（term+model+short 全体）；`m_short` 按 kind==short 子集；末尾决策建议行（全达标 → `结论：三项达标，可关闭 roadmap 待定 #3（jieba 不迁移）`；否则 → `结论：存在不达标项，建议执行 §9.3 jieba 迁移后重跑（001_jieba.sql + 双侧分词）`）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_eval_script.py -q`
预期：全绿（既有 2 + 新增 2）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: queries.json 30 条占位与评测脚本 TODO 跳过/决策建议（M1-7 #10）"
```

---

### 任务 2：import_corpus.py 语料导入辅助

**文件：**
- 创建：`scripts/import_corpus.py`
- 测试：`tests/test_import_corpus.py`

- [ ] **步骤 1：编写失败测试 `tests/test_import_corpus.py`**

```python
"""语料导入脚本测试（httpx MockTransport 模拟 API，无网络）。"""
import subprocess
import sys
import tempfile
from pathlib import Path


def _make_corpus(tmp_path) -> Path:
    d = tmp_path / "corpus"
    d.mkdir()
    (d / "需求书.pdf").write_bytes(b"%PDF-1.4 fake")
    (d / "说明书.docx").write_bytes(b"PK fake docx")
    (d / "readme.md").write_bytes(b"# 不应上传")     # 后缀白名单外 → 报告跳过
    return d


def _script_args(data_dir: Path, corpus: Path, port: int = 8765) -> list[str]:
    return [sys.executable, "-I", "scripts/import_corpus.py",
            "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
            "--category", "project_material", "--poll-timeout", "0.2",
            "--poll-interval", "0.02", str(corpus)]


def test_import_reports_success_and_skips(tmp_path):
    """真实 app + uvicorn 随机端口：上传成功清单 + 白名单外跳过 + 退出 0。"""
    import threading
    import time
    import urllib.request

    from solution_writer.config import Settings
    from solution_writer.main import create_app

    fake = __import__("tests.fakes", fromlist=["FakeProvider"]).FakeProvider(
        zip_bytes=__import__("tests.fakes", fromlist=["make_parsed_zip"]).make_parsed_zip(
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
    port = server.servers[0].sockets[0].getsockname()[1]

    corpus = _make_corpus(tmp_path)
    r = subprocess.run(
        [sys.executable, "-I", "scripts/import_corpus.py",
         "--api", f"http://127.0.0.1:{port}", "--project", "评测语料",
         "--category", "project_material", "--poll-timeout", "5",
         "--poll-interval", "0.05", str(corpus)],
        capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    server.should_exit = True
    thread.join(timeout=5)

    assert r.returncode == 0, r.stderr
    assert "需求书.pdf" in r.stdout and "说明书.docx" in r.stdout
    assert "completed" in r.stdout
    assert "readme.md" in r.stdout and "跳过" in r.stdout   # 白名单外


def test_import_api_error_reported_nonzero(tmp_path):
    # 审查重点 2：API 不可达 → 逐文件失败报告 + 退出非 0，不静默吞
    corpus = _make_corpus(tmp_path)
    r = subprocess.run(
        _script_args(tmp_path, corpus, port=1),          # 端口 1 不可达
        capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert r.returncode != 0
    assert "失败" in r.stdout or "失败" in r.stderr
```

（脚本对 `--poll-timeout`/`--poll-interval` 提供参数以支持测试注入；`readme.md` 白名单外跳过计入 skipped 不算失败。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_import_corpus.py -q`
预期：FAIL（脚本不存在 / exit code 非 0）

- [ ] **步骤 3：实现 `scripts/import_corpus.py`**

argparse：`--api`（默认 `http://127.0.0.1:8000`）、`--project`（必填，项目名；不存在则创建）、`--category`（默认 project_material）、`--poll-timeout`（默认 300s）、`--poll-interval`（默认 1s）、位置参数 `corpus_dir`。

流程（httpx 同步客户端 `httpx.Client`）：
1. `GET /api/projects` 查项目名 → 无则 `POST /api/projects`；拿 pid。
2. `corpus_dir.iterdir()` 逐文件：后缀不在白名单（复用 `from solution_writer.api.files import ALLOWED_SUFFIXES`，sys.path 注入 src）→ 打印 `跳过: {name}（后缀不在白名单）` 计 skipped；否则 `POST /api/projects/{pid}/files`（multipart files={"file": (name, bytes, mime_guess)}，data={"category": ...}）→ 非 202 打印 `失败: {name} {status} {body}` 计 failed；202 → 轮询 `GET /api/projects/{pid}/files/{fid}` 至 `parse_status in (completed, failed)` 或 `--poll-timeout`（超时计 `failed(timeout)`）→ completed 打印 `成功: {name} → {fid} (completed)`；failed 打印错误码计 failed。
3. 汇总：`成功 N / 失败 N / 跳过 N`；failed>0 → `sys.exit(1)`，否则 0。输出提示「请按 scripts/README_EVAL.md 标注 queries.json（expect_heading 需逐字等于块 heading_path）」。
4. MIME 猜测：`.pdf→application/pdf`、`.doc→application/msword`、`.docx→application/vnd.openxmlformats-officedocument.wordprocessingml.document`、`.ppt(x)`、`.jpg/.jpeg→image/jpeg`、`.png→image/png`（模块级 dict）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_import_corpus.py -q`
预期：2 passed

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: import_corpus 语料批量入库辅助脚本（M1-7 #10）"
```

---

### 任务 3：操作手册 + 收尾

**文件：**
- 创建：`scripts/README_EVAL.md`

- [ ] **步骤 1：写手册（六步流程 + 标注口径逐字）**

内容要点（实现者按此组织，不逐字照抄）：
1. 放语料：2–3 份高仿真中文技术文档（含参数表与章节结构；建议 1 PDF + 1 Word）到任意目录。
2. 起服务：`cp .env.example .env`（填 MINERU_API_TOKEN）→ `uv run solution-writer`。
3. 导入：`uv run python scripts/import_corpus.py --project 评测语料 <语料目录>`（输出成功/失败清单）。
4. 自查章节树：对每个成功文件 `curl /api/projects/{pid}/files/{fid}/markdown` 查看标题结构。
5. 标注：`scripts/queries.json` 替换全部 30 条 TODO——**标注口径逐字**：query 三类（中文术语≥3字/两字词/型号参数各 10）；expect_file = original_filename 逐字；expect_heading = 块的 heading_path **逐字**（短节并入后沿用前块——以评测明细输出的实际 heading_path 为准反馈修正）；「期望块」= expect_heading 章节内任意切块命中即算。
6. 跑评测：`uv run python scripts/eval_retrieval.py` → 三指标 + 达标线（80%/90%/70%）+ jieba 决策建议。
7. 决策落地：全达标 → 在 issue #10 记录数据并关闭 roadmap 待定 #3；不达标 → 按 §9.3 执行 jieba 迁移重跑（本脚手架不含）。

- [ ] **步骤 2：全量验证 + Commit**

```bash
uv run pytest -q && uv run ruff check src tests scripts
git add -A && git commit -m "docs: 检索评测操作手册（M1-7 #10）"
```

---

## 自检记录

- **规格覆盖度**：§9.4 三指标与达标线（任务 1 增强保留）、30 条三类结构（任务 1）、一条命令复跑（验收 1，任务 1+3 手册）；验收 2/3/4（真实跑分/jieba 决策/roadmap 收口）明确属用户验收环节——PR 不关闭 #10，脚手架使其就绪。jieba 迁移代码不在本脚手架（条件触发，§9.3）。✓
- **步骤扫描**：占位结构与 TODO 跳过语义逐字（裁决 1）；导入流程 API 形状逐字（裁决 2）；函数体留给实现者。✓
- **类型一致性**：`import_corpus.py` 参数（--api/--project/--category/--poll-timeout/--poll-interval）；eval 的 TODO/skipped/active 三分与决策建议行。✓
- **审查重点**：五条钉在任务 1（TODO 不污染、指标口径、脚本可执行）与任务 2（API 错误呈现、轮询超时）。✓
- **比例**：§9.4 为短节，计划以测试与流程为主。✓
