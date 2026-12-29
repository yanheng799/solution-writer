# M1-2 MinerU 解析链路（happy path）实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 实现解析编排端到端 happy path（issue #5）：上传即自动触发解析，经 Provider 抽象推进 `parse_status` 状态机，MinerU 结果 zip 校验后落盘 markdown/images。

**架构：** ParserProvider Protocol（§10.6）隔离 MinerU HTTP 细节；`services/ingest.py` 持项目级 `asyncio.Lock` 编排 submit→轮询→下载解包→落库；上传端点经 Starlette `BackgroundTask` 触发 `asyncio.create_task`。测试经 `parser_provider_factory` 注入 FakeProvider，CI 不依赖真实 MinerU。

**技术栈：** Python 3.11 / FastAPI / httpx（异步）/ SQLite（M1-1 已交付层）/ pytest

**规格：** docs/m1-design.md §10（权威）+ §7（表结构，已实现）+ §8.1 规则 4（图片落盘，不入库）+ issue #5。执行者两份都读。

**前置事实：** 本分支 `yanheng799/m1-2-mineru-happy-path` 基于 fa42236，**不含** M1-1 代码。M1-1（issue #4）已实现于 `origin/yanheng799/m1-1-storage-crud`（PR #11 open）。本分支采用 **stacked 模式**：任务 1 先 merge 该分支作为基线；PR #11 合并后本分支 rebase 到 main。

## 全局约束

- 状态机唯一权威：docs/m1-design.md §10.3 迁移表；**`uploaded` = PUT 完成**；申请链接成功后仍是 pending。
- MinerU 概念（batch_id/task_id）封装在 `parser/mineru.py` 内，上层只见 `provider_task_id` 字符串（T-5）。
- SQL 只存在于 repositories/migrations（D15）；编排层 DB 操作经 `asyncio.to_thread` 走 FileRepo（§7.3）。
- 时间戳 `utc_now()`（ISO8601 UTC，T-4）；主键 `new_id()`（T-2）。
- MinerU 请求形状按 §10.2 逐字实现：base `https://mineru.net/api/v4`，`Authorization: Bearer {token}`，业务包裹 `{"code": 0, ...}`（code≠0 即错误）。
- M1-2 **不做**（后续切片）：SSE（M1-5）、切块/FTS/images 表入库（M1-3）、网络重试退避与完整错误分类（M1-6）、启动对账（M1-6）、reparse 端点（M1-6）。
- 提交信息用中文 conventional commits（仓库既有风格，如 `feat: M1-1 存储层与项目/文件 CRUD (#4)`）。

## 关键设计裁决（规格未定死处的实现决定）

1. **`ParsePollResult` 增加字段 `detail_state: str`**（Provider 原始 state 串）。理由：§10.3 迁移表要求区分 `waiting-file`（本地已 uploaded，幂等）与 `uploading/pending`（→submitted），但 §10.6 的 `ProviderState` 四值枚举无法表达。枚举保持四值不变。
2. **submit = 申请链接 + PUT 原子完成**，返回 batch_id。编排层拿到返回值后立即落库 batch_id（与 `parse_status="uploaded"` 同次 update）。申请成功但 PUT 失败时，`MinerUError` 携带 `.batch_id` 属性，编排层置 failed 时顺手落库——满足 issue「mineru_batch_id 在申请链接成功时即落库」的可观察语义（uploaded+ 态必有 batch_id）。
3. **M1-2 最小错误分类**（完整分类 M1-6）：Python 异常 → `failed(internal_error)`；`poll` 返回 `FAILED` state → `failed(mineru_failed)`（正常返回非异常，err_msg 透传）；轮询超 `max_poll_seconds` → `failed(poll_timeout)`；token 缺失 → `failed(parse_unavailable)`（§10.1）。
4. **zip 内定位用 basename + 拍平解包**：zip 中找 basename 为 `full.md`/`middle.json` 的条目、含 `images` 段的文件条目，全部拍平写到 `parsed/` 下。理由：MinerU zip 内层目录（`data/.../parsed/`）结构可能随版本变化，basename 定位最稳。真实 zip 结构由验收标准 4（用户手动验证）确认。
5. **Provider 无状态**：每方法内部 `async with httpx.AsyncClient(...)`，无需 aclose，编排层 per-file `factory()` 创建实例用完即弃。
6. **轮询节奏**：间隔 `poll_base_interval`（新 Settings 字段，默认 3.0）起，×1.5，封顶 15s；超时判定用 `settings.max_poll_seconds`。测试经 `poll_base_interval=0.01` 提速。
7. **触发机制**：`upload_file` 返回 `JSONResponse(..., background=BackgroundTask(schedule_parse, request.app, fid))`；`schedule_parse` 内 `asyncio.create_task(parse_file(...))` 并把 Task 强引用登记到 `app.state.parse_tasks`（防 GC），完成时 discard。
8. **防契约破坏**：`DONE` 但 `zip_url is None` → 视为编排异常 → `failed(internal_error)`（防御 Provider 实现缺陷）。

## 审查重点（Review Focus）

规格隐含、且最可能伤到使用者的输入类别（每条已钉进对应任务的测试）：

1. **zip 条目路径穿越**（`../`、绝对路径、`C:\` 盘符）→ 必须拒绝解包而非写出 `parsed/` 之外（任务 2）。
2. **full.md 非 UTF-8 或可见字符 <10** → R1 失败 → 编排置 failed，不得落盘半成品当成功（任务 2 + 任务 4）。
3. **MinerU 业务失败包裹在 HTTP 200 里**（`code≠0`）→ 必须当作错误抛出而非解包 `data` 崩溃（任务 3）。
4. **轮询永不终态**（MinerU 卡 running）→ `max_poll_seconds` 到期必须 `failed(poll_timeout)`，不得永久占锁（任务 4）。
5. **Provider 契约破坏**（DONE 无 zip_url）→ 一行防御转 `failed(internal_error)`，不得 AttributeError 崩协程（任务 4）。

---

### 任务 1：基线合并 + ParserProvider 抽象 + FakeProvider

**文件：**
- 修改：`pyproject.toml`（dependencies 加 `"httpx>=0.27"`）
- 创建：`src/solution_writer/parser/__init__.py`（空）
- 创建：`src/solution_writer/parser/base.py`
- 创建：`tests/fakes.py`
- 测试：`tests/test_parser_base.py`、`tests/test_fakes.py`

- [ ] **步骤 0：合并 M1-1 基线并验证绿**

```bash
git merge origin/yanheng799/m1-1-storage-crud -m "merge: M1-1 存储层基线（PR #11）"
uv sync
uv run pytest -q
```

预期：merge 无冲突；pytest 全绿（M1-1 的 6 个测试文件）。若 httpx 缺失导致 TestClient 报错，`pyproject.toml` dependencies 加 `"httpx>=0.27"` 后 `uv sync`。

- [ ] **步骤 1：编写失败测试 `tests/test_parser_base.py`**

```python
"""ParserProvider 抽象测试（docs/m1-design.md §10.6）。"""
from solution_writer.parser.base import (
    ParseOptions, ParsePollResult, ParseProgress, ParserProvider, ProviderState,
)


def test_provider_state_values():
    assert ProviderState.QUEUED == "queued"
    assert ProviderState.RUNNING == "running"
    assert ProviderState.DONE == "done"
    assert ProviderState.FAILED == "failed"


def test_parse_poll_result_fields():
    r = ParsePollResult(
        state=ProviderState.RUNNING, progress=ParseProgress(extracted_pages=3, total_pages=10),
        zip_url=None, error_code=None, error_message=None, detail_state="running",
    )
    assert r.progress.extracted_pages == 3
    assert r.zip_url is None


def test_protocol_methods():
    assert hasattr(ParserProvider, "submit")
    assert hasattr(ParserProvider, "poll")
    assert hasattr(ParserProvider, "download")
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_parser_base.py -q`
预期：FAIL（`ModuleNotFoundError: solution_writer.parser`）

- [ ] **步骤 3：实现 `src/solution_writer/parser/base.py`**

按 §10.6 逐字落地：`ParseOptions(TypedDict, total=False)` 四键（model_version/language/enable_formula/enable_table）；`ProviderState(StrEnum)` 四值；`ParseProgress`、`ParsePollResult` dataclass（字段含上表测试所列 + **`detail_state: str`**，见裁决 1）；`ParserProvider(Protocol)` 三 async 方法（签名照 §10.6，`submit` 返回 `str`，`download(zip_url: str, dest_dir: Path) -> None`）。

- [ ] **步骤 4：实现 `tests/fakes.py`**

```python
"""FakeProvider 与解析 zip 构造工具（CI 不依赖真实 MinerU，issue #5）。"""
import io
import zipfile

from solution_writer.parser.base import ParsePollResult, ProviderState
from solution_writer.parser.mineru import extract_parsed_zip  # 任务 2 后可用

#: happy path 轮询序列：(ProviderState, MinerU 原始 state)
HAPPY_POLL_STATES = [
    (ProviderState.QUEUED, "waiting-file"),
    (ProviderState.QUEUED, "uploading"),
    (ProviderState.RUNNING, "running"),
    (ProviderState.DONE, "done"),
]


def make_parsed_zip(*, md=None, middle=True, images=(("images/a.jpg", b"\xff\xd8\xe0fakejpg"),),
                    extra_entries=()):
    """构造 MinerU 结果 zip 字节。md 默认 ~40 可见字符；middle=False 模拟 degraded。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data/abc123/parsed/full.md", md if md is not None else "# 标题\n\n" + "内容字符" * 10)
        if middle:
            zf.writestr("data/abc123/parsed/middle.json", '{"pdf_parse_version": "1.0"}')
        for name, data in images:
            zf.writestr(f"data/abc123/parsed/{name}", data)
        for name, data in extra_entries:
            zf.writestr(name, data)
    return buf.getvalue()


class FakeProvider:
    """测试替身：记录调用、按脚本返回轮询序列、download 解包预置 zip。"""

    def __init__(self, *, poll_states=None, zip_bytes=None, submit_error=None,
                 download_error=None, submit_gate=None):
        self._poll_states = poll_states or HAPPY_POLL_STATES
        self._zip_bytes = zip_bytes if zip_bytes is not None else make_parsed_zip()
        self._submit_error = submit_error
        self._download_error = download_error
        self._submit_gate = submit_gate
        self._seq = 0
        self._queues: dict[str, list] = {}
        self.submit_calls: list[str] = []          # filename 序列
        self.download_calls: list[str] = []        # zip_url 序列
        self.poll_snapshots: list = []             # 每次 poll 前 poll_hook() 的返回值

    async def submit(self, file_path, filename, options):
        if self._submit_gate is not None:
            await self._submit_gate.wait()
        self.submit_calls.append(filename)
        self._seq += 1
        task_id = f"fake-{self._seq}"
        if self._submit_error is not None:
            raise self._submit_error
        self._queues[task_id] = list(self._poll_states)
        return task_id

    async def poll(self, provider_task_id):
        if self.poll_hook is not None:
            self.poll_snapshots.append(self.poll_hook())
        queue = self._queues[provider_task_id]
        state, detail = queue.pop(0) if queue else self._poll_states[-1]
        if state is ProviderState.DONE:
            return ParsePollResult(state=state, progress=None, zip_url="http://fake/zip",
                                   error_code=None, error_message=None, detail_state=detail)
        if state is ProviderState.FAILED:
            return ParsePollResult(state=state, progress=None, zip_url=None,
                                   error_code="E999", error_message=detail,
                                   detail_state=detail)
        return ParsePollResult(state=state, progress=None, zip_url=None,
                               error_code=None, error_message=None, detail_state=detail)

    async def download(self, zip_url, dest_dir):
        self.download_calls.append(str(zip_url))
        if self._download_error is not None:
            raise self._download_error
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest_dir / "fake.zip"
        tmp.write_bytes(self._zip_bytes)
        try:
            extract_parsed_zip(tmp, dest_dir)  # 走真实落盘路径
        finally:
            tmp.unlink(missing_ok=True)

    poll_hook = None
```

注意：`poll_hook` 作为类属性 None、实例可覆盖（`fake.poll_hook = lambda: ...`）。`extract_parsed_zip` 在任务 2 才存在——本任务先写 `test_fakes.py` 中不依赖 download 的两个测试，download 测试随任务 2 补（步骤 5 注明）。

- [ ] **步骤 5：编写 `tests/test_fakes.py`（本任务仅以下两个测试）**

为避免本任务依赖任务 2 的 `extract_parsed_zip`，`tests/fakes.py` 中**不要**模块级 import `extract_parsed_zip`——把它移进 `download` 方法内部延迟导入（任务 2 完成后自然可用）。测试文件内容：

```python
"""FakeProvider 行为测试（测试基建自身正确性）。"""
import asyncio

from solution_writer.parser.base import ProviderState
from tests.fakes import FakeProvider


def test_submit_returns_incrementing_ids():
    fake = FakeProvider()
    id1 = asyncio.run(fake.submit(None, "a.pdf", {}))
    id2 = asyncio.run(fake.submit(None, "b.pdf", {}))
    assert id1 == "fake-1" and id2 == "fake-2"
    assert fake.submit_calls == ["a.pdf", "b.pdf"]


def test_poll_follows_script_then_repeats_last():
    fake = FakeProvider(poll_states=[(ProviderState.RUNNING, "running"),
                                     (ProviderState.DONE, "done")])
    tid = asyncio.run(fake.submit(None, "a.pdf", {}))
    r1 = asyncio.run(fake.poll(tid))
    assert r1.state is ProviderState.RUNNING and r1.detail_state == "running"
    r2 = asyncio.run(fake.poll(tid))
    assert r2.state is ProviderState.DONE and r2.zip_url == "http://fake/zip"
    r3 = asyncio.run(fake.poll(tid))  # 队列耗尽重复末项（超时测试依赖）
    assert r3.state is ProviderState.DONE
```

- [ ] **步骤 6：运行两个测试文件验证通过**

运行：`uv run pytest tests/test_parser_base.py tests/test_fakes.py -q`
预期：5 passed

- [ ] **步骤 7：Commit**

```bash
git add -A && git commit -m "feat: ParserProvider 抽象与 FakeProvider 测试替身（M1-2 #5）"
```

---

### 任务 2：zip 校验与解包 `extract_parsed_zip`

**文件：**
- 修改：`src/solution_writer/parser/mineru.py`（新建，本任务只含 extract 部分）
- 测试：`tests/test_parser_mineru.py`、补 `tests/test_fakes.py` download 测试

- [ ] **步骤 1：编写失败测试 `tests/test_parser_mineru.py`**

```python
"""zip 校验与解包测试（docs/m1-design.md §10.5 R1–R4）。"""
import pytest

from solution_writer.parser.mineru import ParseValidationError, extract_parsed_zip
from tests.fakes import make_parsed_zip


def _extract(zip_bytes, tmp_path):
    src = tmp_path / "result.zip"
    src.write_bytes(zip_bytes)
    dest = tmp_path / "parsed"
    return extract_parsed_zip(src, dest)


def test_happy_path_extracts_md_middle_images(tmp_path):
    result = _extract(make_parsed_zip(), tmp_path)
    assert (tmp_path / "parsed" / "full.md").is_file()
    assert (tmp_path / "parsed" / "middle.json").is_file()
    assert (tmp_path / "parsed" / "images" / "a.jpg").is_file()
    assert result["markdown_path"].endswith("full.md")
    assert result["middle_json_path"] is not None


def test_missing_middle_json_degraded(tmp_path):
    result = _extract(make_parsed_zip(middle=False), tmp_path)
    assert result["middle_json_path"] is None
    assert (tmp_path / "parsed" / "full.md").is_file()


def test_bad_zip_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="zip"):
        _extract(b"not a zip at all........", tmp_path)


def test_full_md_too_short_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="full.md"):
        _extract(make_parsed_zip(md="# t\n\n短"), tmp_path)


def test_full_md_invalid_utf8_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="full.md"):
        _extract(make_parsed_zip(md=b"\xff\xfe\x00broken"), tmp_path)


@pytest.mark.parametrize("evil", [
    "data/../evil.txt",                       # 相对穿越
    "/abs/evil.txt",                          # 绝对路径
    "data\\..\\evil.txt",                     # Windows 反斜杠
    "C:/evil.txt",                            # 盘符
])
def test_path_traversal_entries_rejected(tmp_path, evil):
    with pytest.raises(ParseValidationError, match="路径"):
        _extract(make_parsed_zip(extra_entries=[(evil, b"x")]), tmp_path)


def test_images_without_references_still_extracted(tmp_path):
    # R4 尽力：图片落盘与 md 引用无关
    _extract(make_parsed_zip(images=(("images/x.png", b"png"), ("images/y.jpg", b"j"))), tmp_path)
    assert (tmp_path / "parsed" / "images" / "x.png").is_file()
    assert (tmp_path / "parsed" / "images" / "y.jpg").is_file()
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_parser_mineru.py -q`
预期：FAIL（`mineru` 模块不存在）

- [ ] **步骤 3：实现 `src/solution_writer/parser/mineru.py` 的 extract 部分**

签名与规则（§10.5，防穿越判定逐字采用）：

```python
class ParseValidationError(Exception):
    """zip 校验失败（R1/R2；R3/R4 尽力项不失败）。"""


def extract_parsed_zip(zip_path: Path, dest_dir: Path) -> dict:
    """解包 MinerU 结果 zip 到 dest_dir（拍平），返回 {"markdown_path", "middle_json_path"}。

    - R2：zipfile.BadZipFile → ParseValidationError("结果包不是有效 zip");
      每个条目名 n 校验（ZipInfo.filename 以 posix 风格存储）：
      n.startswith("/") or ".." in n.split("/") or "\\" in n or re.match(r"^[A-Za-z]:", n)
      → ParseValidationError(f"条目路径非法: {n}")
    - 定位（basename 策略，裁决 4）：
      md_entry = [n for n in namelist if n.split("/")[-1] == "full.md"]，空 → R1 失败
      middle_entry / images 条目（路径含 "images" 段且非目录）同理
    - R1：zf.read(md_entry).decode("utf-8") 失败 → ParseValidationError("full.md 不是有效 UTF-8");
      len("".join(text.split())) < 10 → ParseValidationError("full.md 可见字符不足")
    - 落盘：dest_dir/full.md；middle.json 找到才写；images/<basename>（拍平，覆盖同名）
    - 返回 {"markdown_path": str(dest_dir / "full.md"),
            "middle_json_path": str(dest_dir / "middle.json") if 找到 else None}
    """
```

`BadZipFile` 由调用处 try/except 转 `ParseValidationError("结果包不是有效 zip")`。dest_dir 由调用方确保存在。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_parser_mineru.py -q`
预期：10 passed（7 个测试函数含参数化）

- [ ] **步骤 5：补 `tests/test_fakes.py` download 测试并运行**

```python
def test_download_extracts_zip_to_dest(tmp_path):
    from tests.fakes import FakeProvider
    fake = FakeProvider()
    asyncio.run(fake.download("http://fake/zip", tmp_path))
    assert (tmp_path / "full.md").is_file()
    assert (tmp_path / "images" / "a.jpg").is_file()
    assert fake.download_calls == ["http://fake/zip"]


def test_download_error_passthrough(tmp_path):
    from solution_writer.parser.mineru import ParseValidationError
    fake = FakeProvider(download_error=ParseValidationError("bad"))
    with pytest.raises(ParseValidationError):
        asyncio.run(fake.download("http://fake/zip", tmp_path))
```

运行：`uv run pytest tests/test_fakes.py -q`
预期：4 passed。同时移除 `fakes.py` download 内对 `extract_parsed_zip` 的延迟导入注释。

- [ ] **步骤 6：Commit**

```bash
git add -A && git commit -m "feat: MinerU 结果 zip 校验与解包（R1/R2 必需 R3/R4 尽力）（M1-2 #5）"
```

---

### 任务 3：MinerUProvider（httpx 异步）

**文件：**
- 修改：`src/solution_writer/parser/mineru.py`（追加 Provider 部分）
- 测试：`tests/test_parser_mineru.py`（追加 Provider 测试类）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_parser_mineru.py`）**

```python
"""MinerUProvider 单元测试：httpx.MockTransport 模拟 API，无网络。"""
import json

import httpx
import pytest

from solution_writer.config import Settings
from solution_writer.parser.base import ParseOptions, ProviderState
from solution_writer.parser.mineru import MinerUError, MinerUProvider


def _settings(tmp_path, **kw):
    return Settings(data_dir=tmp_path / "data", _env_file=None,
                    mineru_api_token="tok", **kw)


def _provider(tmp_path, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MinerUProvider(_settings(tmp_path), client=client)


async def _submit(provider, tmp_path):
    f = tmp_path / "需求书.pdf"
    f.write_bytes(b"%PDF fake")
    return await provider.submit(f, "需求书.pdf",
                                 ParseOptions(model_version="vlm", language="ch",
                                              enable_formula=True, enable_table=True))


def test_submit_requests_batch_and_puts_file(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/file-urls/batch":
            seen["auth"] = request.headers["Authorization"]
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "b-1", "file_urls": ["http://test/put"]}})
        if request.url.path == "/put":
            seen["put_body"] = request.read()
            return httpx.Response(200)
        raise AssertionError(request.url.path)

    provider = _provider(tmp_path, handler)
    batch_id = asyncio.run(_submit(provider, tmp_path))
    assert batch_id == "b-1"
    assert seen["auth"] == "Bearer tok"
    assert seen["body"]["files"] == [{"name": "需求书.pdf"}]
    assert seen["body"]["model_version"] == "vlm" and seen["body"]["language"] == "ch"
    assert seen["put_body"] == b"%PDF fake"


def test_submit_code_nonzero_raises(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"code": 40100, "msg": "token 无效", "trace_id": "t-1"})

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError, match="token 无效") as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.batch_id is None          # 申请阶段失败无 batch_id
    assert ei.value.trace_id == "t-1"


def test_submit_put_failure_carries_batch_id(tmp_path):
    def handler(request):
        if request.url.path == "/file-urls/batch":
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "b-9", "file_urls": ["http://test/put"]}})
        return httpx.Response(500)

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.batch_id == "b-9"         # 裁决 2：PUT 失败异常携带 batch_id


def test_poll_maps_mineru_states(tmp_path):
    cases = [
        ("waiting-file", ProviderState.QUEUED),
        ("uploading", ProviderState.QUEUED),
        ("pending", ProviderState.QUEUED),
        ("running", ProviderState.RUNNING),
        ("converting", ProviderState.RUNNING),
        ("done", ProviderState.DONE),
        ("failed", ProviderState.FAILED),
    ]
    for mineru_state, expected in cases:
        def handler(request, _s=mineru_state):
            result = {"state": _s, "task_id": "tk-1", "full_zip_url": None,
                      "err_code": None, "err_msg": None}
            if _s == "done":
                result["full_zip_url"] = "http://test/zip"
            if _s == "failed":
                result.update(err_code=100, err_msg="解析失败")
            return httpx.Response(200, json={"code": 0, "data": {"extract_result": [result]}})

        provider = _provider(tmp_path, handler)
        r = asyncio.run(provider.poll("b-1"))
        assert r.state is expected, mineru_state
        assert r.detail_state == mineru_state
        if mineru_state == "done":
            assert r.zip_url == "http://test/zip"
        if mineru_state == "failed":
            assert r.error_code == 100 and r.error_message == "解析失败"


def test_poll_reports_progress(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"code": 0, "data": {"extract_result": [{
            "state": "running", "extract_progress": {"extracted_pages": 12, "total_pages": 45}}]}})

    provider = _provider(tmp_path, handler)
    r = asyncio.run(provider.poll("b-1"))
    assert r.progress.extracted_pages == 12 and r.progress.total_pages == 45


def test_download_downloads_and_extracts(tmp_path):
    zip_bytes = make_parsed_zip()

    def handler(request):
        return httpx.Response(200, content=zip_bytes)

    provider = _provider(tmp_path, handler)
    dest = tmp_path / "parsed"
    asyncio.run(provider.download("http://test/zip", dest))
    assert (dest / "full.md").is_file()


def test_download_bad_zip_raises(tmp_path):
    def handler(request):
        return httpx.Response(200, content=b"garbage")

    provider = _provider(tmp_path, handler)
    with pytest.raises(ParseValidationError):
        asyncio.run(provider.download("http://test/zip", tmp_path))
```

注意：`MinerUProvider(settings, client=None)` —— `client` 参数仅供测试注入（生产为 None 时方法内自建 `httpx.AsyncClient`，裁决 5）。测试文件顶部补 `import asyncio`。

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_parser_mineru.py -q -k Provider`
预期：FAIL（`MinerUProvider` 不存在）

- [ ] **步骤 3：实现 MinerUProvider**

追加到 `parser/mineru.py`（请求形状按 §10.2 逐字）：

```python
class MinerUError(Exception):
    """MinerU API 错误（code≠0 / HTTP 异常 / PUT 失败）。

    属性：code（业务码或 HTTP 状态码）、trace_id、batch_id（申请成功后失败的场景携带，
    编排层置 failed 时落库——issue #5「申请链接成功即落库」）。
    """

_PUT_TIMEOUT = 300   # §10.2 超时基线：上传 300s、下载 300s、其余读 120s
_GET_TIMEOUT = 120

_STATE_MAP = {"waiting-file": ProviderState.QUEUED, "uploading": ProviderState.QUEUED,
              "pending": ProviderState.QUEUED, "running": ProviderState.RUNNING,
              "converting": ProviderState.RUNNING, "done": ProviderState.DONE,
              "failed": ProviderState.FAILED}


class MinerUProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client   # None 时每方法内 async with httpx.AsyncClient() 自建

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._settings.mineru_api_token}"}

    def _unwrap(self, resp: httpx.Response, *, batch_id: str | None = None) -> dict:
        """code≠0 → MinerUError(msg, code, trace_id, batch_id)；返回 data。"""
        # resp.raise_for_status() 的 HTTPStatusError 也转 MinerUError（network 类，M1-6 细分）

    async def submit(self, file_path, filename, options) -> str:
        # ① POST {base}/file-urls/batch  json={"files": [{"name": filename}], **options}
        #    （options 四键平铺进请求体；无 is_ocr——§10.6 ParseOptions 无此键）
        # ② PUT data["file_urls"][0]，content=file_path.read_bytes()，无鉴权头，timeout=_PUT_TIMEOUT
        #    非 2xx → MinerUError(..., batch_id=bid)
        # 返回 data["batch_id"]
        ...

    async def poll(self, provider_task_id: str) -> ParsePollResult:
        # GET {base}/extract-results/batch/{provider_task_id}
        # item = data["extract_result"][0]（单文件单 batch，§5.3 被否项②）
        # state = _STATE_MAP[item["state"]]；未知 state → MinerUError
        # progress: item.get("extract_progress") 非空 → ParseProgress(**它)
        # DONE → zip_url=item["full_zip_url"]；FAILED → error_code=item["err_code"], error_message=item["err_msg"]
        ...

    async def download(self, zip_url: str, dest_dir: Path) -> None:
        # GET zip_url（无鉴权头）流式写 dest_dir/"result.zip.tmp"（临时文件，200MB 不入内存），
        # HTTP 非 2xx → MinerUError；BadZipFile/校验失败经 extract_parsed_zip 的 ParseValidationError 冒泡；
        # finally 删临时文件
        ...
```

`unwrap` 与网络异常（`httpx.HTTPError`）→ `MinerUError(str(e), batch_id=batch_id)`（M1-6 再细分错误码）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_parser_mineru.py -q`
预期：18 passed（extract 10 + provider 8）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: MinerUProvider——申请链接+PUT/轮询映射/下载解包（M1-2 #5）"
```

---

### 任务 4：ingest 编排（锁 / 状态机推进 / 轮询循环 / 终态）

**文件：**
- 创建：`src/solution_writer/services/__init__.py`（空）
- 创建：`src/solution_writer/services/ingest.py`
- 修改：`src/solution_writer/config.py`（Settings 加 `poll_base_interval: float = 3.0`）
- 修改：`src/solution_writer/main.py`（create_app 组装编排依赖）
- 修改：`tests/conftest.py`（make_app 支持 provider 注入）
- 测试：`tests/test_ingest.py`

- [ ] **步骤 1：修改 `config.py` 与 `conftest.py`**

`config.py` Settings 增加（设计 §12 之外的新增内部参数，用途见裁决 6）：

```python
    poll_base_interval: float = 3.0  # 轮询起始间隔秒，×1.5 封顶 15s（§10.3）
```

`tests/conftest.py` 的 `_make` 改为：

```python
    def _make(*, provider_factory=None, **overrides) -> object:
        settings = Settings(data_dir=tmp_path / "data", _env_file=None, **overrides)
        return create_app(settings, parser_provider_factory=provider_factory)
```

- [ ] **步骤 2：修改 `main.py` 的 `create_app`**

签名改为 `def create_app(settings: Settings | None = None, parser_provider_factory=None) -> FastAPI:`，`app.state` 增加（import 延迟到函数内避免循环依赖——在 `services.ingest` 顶部 import 本模块不反向 import main，故直接顶部 import 即可）：

```python
    from solution_writer.parser.mineru import MinerUProvider
    app.state.parser_provider_factory = parser_provider_factory or (
        lambda: MinerUProvider(settings))
    app.state.project_locks: dict[str, asyncio.Lock] = {}
    app.state.parse_tasks: set[asyncio.Task] = set()
```

- [ ] **步骤 3：编写失败测试 `tests/test_ingest.py`**

测试直接 `await parse_file(app, fid)`（不经 HTTP，接线在任务 5），DB 断言用同步 FileRepo（WAL 下跨线程读安全）。公共前置 helper：

```python
"""ingest 编排测试（FakeProvider 注入，docs/m1-design.md §10.1/§10.3/§10.5）。"""
import asyncio

from fastapi.testclient import TestClient

from solution_writer.repositories.files import FileRepo
from solution_writer.parser.base import ProviderState
from solution_writer.parser.mineru import MinerUError, ParseValidationError
from solution_writer.services.ingest import parse_file
from tests.fakes import FakeProvider

PDF = b"%PDF-1.4 fake"


def _setup(make_app, fake, **app_kw):
    app = make_app(provider_factory=lambda: fake, **app_kw)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files",
                       files={"file": ("a.pdf", PDF, "application/pdf")},
                       data={"category": "project_material"})
    return app, resp.json()["id"]


def _wait_terminal(app, fid, timeout=5.0) -> str:
    import time
    repo = FileRepo(app.state.db)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = repo.get(fid)["parse_status"]
        if status in ("completed", "failed"):
            return status
        time.sleep(0.01)
    raise AssertionError(f"超时未到终态: {status}")


def test_happy_path_state_sequence_and_artifacts(make_app, tmp_path):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake)
    fake.poll_hook = lambda: FileRepo(app.state.db).get(fid)["parse_status"]

    asyncio.run(parse_file(app, fid))

    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"
    # 状态迁移序列：4 次 poll 前的快照（submit 落库 uploaded 之后才进入轮询）
    assert fake.poll_snapshots == ["uploaded", "submitted", "parsing", "parsing"]
    assert row["mineru_batch_id"].startswith("fake-")
    assert row["markdown_path"] is not None
    assert row["parse_error_code"] is None and row["parse_started_at"] and row["parse_finished_at"]
    parsed = tmp_path / "data" / "projects" / row["project_id"] / "files" / fid / "parsed"
    assert (parsed / "full.md").is_file()
    assert (parsed / "images" / "a.jpg").is_file()
    # degraded 不发生：middle.json 存在
    assert row["middle_json_path"] is not None


def test_degraded_when_middle_json_missing(make_app):
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(middle=False))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"
    assert row["middle_json_path"] is None


def test_token_missing_fails_parse_unavailable(make_app):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake, mineru_api_token="")   # conftest _env_file=None，无 .env 污染
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "parse_unavailable"
    assert "MINERU_API_TOKEN" in row["parse_error_message"]
    assert fake.submit_calls == []                            # 未触达 Provider


def test_project_lock_serializes_same_project(make_app):
    fake = FakeProvider()
    gate = asyncio.Event()
    fake._submit_gate = gate
    app, fid_a = _setup(make_app, fake)
    pid = FileRepo(app.state.db).get(fid_a)["project_id"]
    # 同项目第二文件
    resp = TestClient(app).post(f"/api/projects/{pid}/files",
                                files={"file": ("b.pdf", PDF, "application/pdf")},
                                data={"category": "project_material"})
    fid_b = resp.json()["id"]

    async def scenario():
        t_a = asyncio.create_task(parse_file(app, fid_a))
        await asyncio.sleep(0.05)               # A 进入 submit，挂在 gate
        t_b = asyncio.create_task(parse_file(app, fid_b))
        await asyncio.sleep(0.05)
        assert len(fake.submit_calls) == 1       # B 仍在等锁，未 submit
        gate.set()
        await asyncio.gather(t_a, t_b)

    asyncio.run(scenario())
    assert FileRepo(app.state.db).get(fid_a)["parse_status"] == "completed"
    assert FileRepo(app.state.db).get(fid_b)["parse_status"] == "completed"


def test_cross_project_parallel(make_app):
    fake = FakeProvider()
    app, fid_a = _setup(make_app, fake)
    pid_b = TestClient(app).post("/api/projects", json={"name": "Q"}).json()["id"]
    fid_b = TestClient(app).post(f"/api/projects/{pid_b}/files",
                                 files={"file": ("b.pdf", PDF, "application/pdf")},
                                 data={"category": "project_material"}).json()["id"]

    async def scenario():
        t1 = asyncio.create_task(parse_file(app, fid_a))
        t2 = asyncio.create_task(parse_file(app, fid_b))
        await asyncio.gather(t1, t2)

    asyncio.run(scenario())
    # 两个文件都被 submit（跨项目无互斥；同项目互斥由上一测试钉住）
    assert len(fake.submit_calls) == 2


def test_poll_timeout_fails_poll_timeout(make_app):
    fake = FakeProvider(poll_states=[(ProviderState.QUEUED, "uploading")])  # 永不终态
    app, fid = _setup(make_app, fake, max_poll_seconds=0, poll_base_interval=0.01)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "poll_timeout"


def test_provider_failed_state_fails_mineru_failed(make_app):
    fake = FakeProvider(poll_states=[(ProviderState.FAILED, "OCR 异常")])
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "mineru_failed"
    assert row["parse_error_message"] == "OCR 异常"


def test_download_validation_failure_fails_internal_error(make_app):
    fake = FakeProvider(download_error=ParseValidationError("full.md 可见字符不足"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "internal_error"


def test_done_without_zip_url_fails_internal_error(make_app):
    # 审查重点 5：Provider 契约破坏防御
    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])
    fake_download_broken = fake
    async def broken_download(zip_url, dest_dir):
        fake_download_broken.download_calls.append(zip_url)   # 不落盘 full.md
    fake.download = broken_download
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "internal_error"


def test_submit_put_failure_persists_batch_id(make_app):
    fake = FakeProvider(submit_error=MinerUError("PUT 失败", batch_id="fake-b-9"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed" and row["parse_error_code"] == "internal_error"
    assert row["mineru_batch_id"] == "fake-b-9"    # 裁决 2：申请成功即落库


def test_double_parse_is_noop(make_app):
    fake = FakeProvider()
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))   # 第一次 completed
    asyncio.run(parse_file(app, fid))   # 第二次：非 pending 直接返回
    assert len(fake.submit_calls) == 1
```

- [ ] **步骤 4：运行验证失败**

运行：`uv run pytest tests/test_ingest.py -q`
预期：FAIL（`services.ingest` 不存在 / create_app 不接受 factory 参数）

- [ ] **步骤 5：实现 `services/ingest.py`**

接口与编排算法（DB 调用全部 `await asyncio.to_thread(...)` 包裹；`repo`/`settings`/`db` 从 `app.state` 取）：

```python
"""解析编排：上传 → Provider → 轮询 → 下载校验 → 落库（docs/m1-design.md §10）。"""

def get_project_lock(app, project_id: str) -> asyncio.Lock:
    """按项目取锁；dict 无并发写风险（事件循环单线程内 get-or-create）。"""
    lock = app.state.project_locks.get(project_id)
    if lock is None:
        lock = app.state.project_locks[project_id] = asyncio.Lock()
    return lock


#: ProviderState.QUEUED detail → 本地状态（§10.3 映射；waiting-file = 本地已 uploaded，无迁移）
_QUEUED_TRANSITIONS = {"uploading": "submitted", "pending": "submitted"}


def next_parse_status(current: str, result: ParsePollResult) -> str | None:
    """迁移表纯函数：返回应迁入的状态，None = 不迁移。

    - RUNNING → "parsing"（current 已是 parsing 则 None）
    - QUEUED 且 detail_state in _QUEUED_TRANSITIONS → "submitted"（仅 current=="uploaded" 时）
    - QUEUED + waiting-file、其他 → None
    """
```

```python
async def parse_file(app, file_id: str) -> None:
    """单文件解析编排：拿锁 → token 检查 → submit → 轮询 → 下载校验 → 终态落库。"""
    settings = app.state.settings
    repo = FileRepo(app.state.db)
    async with get_project_lock(app, (await asyncio.to_thread(repo.get, file_id))["project_id"]):
        row = await asyncio.to_thread(repo.get, file_id)
        if row["parse_status"] != "pending":
            return                                   # 幂等：completed/failed/在途均跳过
        if not settings.mineru_api_token:            # §10.1
            await asyncio.to_thread(repo.update, file_id, parse_status="failed",
                parse_error_code="parse_unavailable",
                parse_error_message="MINERU_API_TOKEN 未配置：在 .env 配置后可重新解析")
            return
        await asyncio.to_thread(repo.update, file_id, parse_started_at=utc_now())
        provider = app.state.parser_provider_factory()
        try:
            batch_id = await provider.submit(Path(row["stored_path"]), row["original_filename"],
                                             _PARSE_OPTIONS)
            await asyncio.to_thread(repo.update, file_id, mineru_batch_id=batch_id,
                                    parse_status="uploaded")
            await _poll_loop(app, provider, batch_id, file_id, row)   # 内部到达 DONE/FAILED/超时即返回
        except Exception as e:                       # M1-2 最小失败处理（裁决 3）
            fields = dict(parse_status="failed", parse_error_code="internal_error",
                          parse_error_message=str(e) or type(e).__name__,
                          parse_finished_at=utc_now())
            bid = getattr(e, "batch_id", None)       # PUT 失败场景落库（裁决 2）
            if bid:
                fields["mineru_batch_id"] = bid
            await asyncio.to_thread(repo.update, file_id, **fields)

async def _poll_loop(app, provider, batch_id, file_id, row) -> None:
    settings = app.state.settings
    repo = FileRepo(app.state.db)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.max_poll_seconds
    interval = settings.poll_base_interval
    current = "uploaded"
    while True:
        result = await provider.poll(batch_id)
        if result.state is ProviderState.DONE:
            if not result.zip_url:                   # 契约破坏防御（审查重点 5）
                raise MinerUError("DONE 但缺少 zip_url")
            await asyncio.to_thread(repo.update, file_id, full_zip_url=result.zip_url)
            parsed_dir = Path(row["stored_path"]).parent / "parsed"
            await provider.download(result.zip_url, parsed_dir)   # 内部 R1/R2 校验，失败抛异常
            has_middle = (parsed_dir / "middle.json").is_file()
            await asyncio.to_thread(repo.update, file_id, parse_status="completed",
                markdown_path=str(parsed_dir / "full.md"),
                middle_json_path=str(parsed_dir / "middle.json") if has_middle else None,
                parse_finished_at=utc_now())
            return
        if result.state is ProviderState.FAILED:
            await asyncio.to_thread(repo.update, file_id, parse_status="failed",
                parse_error_code="mineru_failed",
                parse_error_message=result.error_message or "MinerU 解析失败",
                parse_finished_at=utc_now())
            return
        new_status = next_parse_status(current, result)
        if new_status and new_status != current:
            await asyncio.to_thread(repo.update, file_id, parse_status=new_status)
            current = new_status
        if loop.time() + interval >= deadline:       # 下一轮将越界 → 超时（审查重点 4）
            await asyncio.to_thread(repo.update, file_id, parse_status="failed",
                parse_error_code="poll_timeout",
                parse_error_message=f"轮询超过 {settings.max_poll_seconds}s 未到终态",
                parse_finished_at=utc_now())
            return
        await asyncio.sleep(interval)
        interval = min(interval * 1.5, 15.0)

_PARSE_OPTIONS: ParseOptions = {"model_version": "vlm", "language": "ch",
                                "enable_formula": True, "enable_table": True}   # §10.1

async def schedule_parse(app, file_id: str) -> None:
    """BackgroundTask 入口：create_task 并登记强引用（防 GC），完成时清除。"""
    task = asyncio.create_task(parse_file(app, file_id))
    app.state.parse_tasks.add(task)
    task.add_done_callback(app.state.parse_tasks.discard)
```

注意：超时测试传 `max_poll_seconds=0`——`deadline = loop.time() + 0`，首轮 poll 后 `loop.time() + interval >= deadline` 恒真 → 首次 poll 后即超时。这符合语义（上限 0 = 不容许轮询）。

- [ ] **步骤 6：运行验证通过**

运行：`uv run pytest tests/test_ingest.py -q`
预期：11 passed

- [ ] **步骤 7：全量回归**

运行：`uv run pytest -q`
预期：全绿（M1-1 既有 + 新增）

- [ ] **步骤 8：Commit**

```bash
git add -A && git commit -m "feat: ingest 解析编排——项目锁/状态机/轮询/终态落库（M1-2 #5）"
```

---

### 任务 5：上传端点接线（上传即触发）

**文件：**
- 修改：`src/solution_writer/api/files.py`（`upload_file` 尾部）
- 测试：`tests/test_ingest.py`（追加端到端测试）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_ingest.py`）**

```python
def test_upload_triggers_parse_end_to_end(make_app):
    """验收标准 1 全链路：POST files 202 → 后台解析 → GET 状态与产物。"""
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 网络架构\n\n本项目采用核心交换机 S12700E。" + "补充内容" * 10))
    app = make_app(provider_factory=lambda: fake)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files",
                       files={"file": ("需求书.pdf", PDF, "application/pdf")},
                       data={"category": "project_material"})
    assert resp.status_code == 202
    assert resp.json()["parse_status"] == "pending"       # 响应即返，解析异步
    fid = resp.json()["id"]
    assert _wait_terminal(app, fid) == "completed"        # 复用文件头已有的 repo 版 helper
    detail = client.get(f"/api/projects/{pid}/files/{fid}").json()
    assert detail["mineru_batch_id"].startswith("fake-")
    md = client.get(f"/api/projects/{pid}/files/{fid}/markdown")
    assert md.status_code == 200 and "S12700E" in md.text
    parsed = app.state.settings.data_dir / "projects" / pid / "files" / fid / "parsed"
    assert (parsed / "full.md").is_file()
    assert (parsed / "images" / "a.jpg").is_file()
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_ingest.py -k end_to_end -q`
预期：FAIL（上传后永远 pending——未接线）

- [ ] **步骤 3：修改 `api/files.py::upload_file`**

- 签名加 `request: Request`（import 已有 deps 用法一致）；
- 尾部 `row = FileRepo(db).create(...)` 之后改为返回带 background 的响应（import `from starlette.background import BackgroundTask`、`from solution_writer.services.ingest import schedule_parse`）：

```python
    body = { ...同现有返回 dict... }
    return JSONResponse(status_code=202, content=body,
                        background=BackgroundTask(schedule_parse, request.app, file_id))
```

（原 `return {...}` dict 的隐式 JSONResponse 替换为显式构造；字段与现状逐字一致。）

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_ingest.py -q`
预期：12 passed

- [ ] **步骤 5：全量回归 + lint**

运行：`uv run pytest -q && uv run ruff check src tests`
预期：全绿、无 lint 告警

- [ ] **步骤 6：Commit**

```bash
git add -A && git commit -m "feat: 上传即触发解析（BackgroundTask 接线）（M1-2 #5）"
```

---

### 任务 6：收尾（.env.example / 真实链路说明 / 验收勾选）

**文件：**
- 创建：`.env.example`

- [ ] **步骤 1：创建 `.env.example`（§12 逐字）**

```bash
# MinerU 精准解析 Token（https://mineru.net 申请；缺失→文件 failed(parse_unavailable)）
MINERU_API_TOKEN=

# 以下均有默认值，按需覆盖
# SOLUTION_WRITER_DATA_DIR=./data
# SOLUTION_WRITER_MINERU_BASE_URL=https://mineru.net/api/v4
# SOLUTION_WRITER_MAX_POLL_SECONDS=1800
# SOLUTION_WRITER_POLL_BASE_INTERVAL=3.0
# DASHSCOPE_API_KEY=
```

- [ ] **步骤 2：全量验证**

```bash
uv run pytest -q && uv run ruff check src tests
```

预期：全绿。git status 干净（.env 不存在即不会被误提交；确认 `.gitignore` 已含 `.env`）。

- [ ] **步骤 3：Commit**

```bash
git add .env.example && git commit -m "docs: .env.example 配置模板（M1-2 #5）"
```

- [ ] **步骤 4：真实验证（用户执行）**

验收标准 4 需用户持真 token 手动验证：`cp .env.example .env` 填入 token → `uv run solution-writer` → curl 上传一份真实 PDF → 观察 `GET /files/{fid}` 推进到 completed → 在 issue #5 评论记录后勾选。此步骤不由本计划自动完成。

---

## 自检记录

- **规格覆盖度**：§10.6 抽象（任务 1）、§10.5 校验落盘（任务 2）、§10.2 调用链（任务 3）、§10.1 token/§10.3 状态机+锁+轮询（任务 4）、上传即触发（任务 5）、.env.example（任务 6）。issue 验收 1（任务 4+5）、2（任务 4）、3（任务 4）、4（任务 6 留给用户）。✓
- **步骤扫描**：所有实现步骤给到签名+规格取值+裁决引用；算法仅编排循环与 extract 规则给出（规格精确值，实现者无二选择）。✓
- **类型一致性**：`extract_parsed_zip(zip_path, dest_dir) -> dict`（任务 2 定义，任务 3 download 与 FakeProvider 使用）；`ParsePollResult.detail_state`（任务 1 定义，任务 3/4 使用）；`parser_provider_factory`（任务 4 定义，任务 4/5 使用）；`schedule_parse(app, file_id)`（任务 4 定义，任务 5 使用）。✓
- **审查重点**：五条分别钉在任务 2（穿越/UTF-8）、任务 3（code≠0）、任务 4（超时/契约破坏）。✓
- **比例**：计划 ≈ 规格 §10 的 1.5 倍，代码块为签名、测试断言与规格映射表，非实现抄本。✓
