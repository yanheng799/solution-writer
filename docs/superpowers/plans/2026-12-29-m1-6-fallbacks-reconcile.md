# M1-6 解析兜底与启动对账 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 补全解析故障面（issue #9）：§10.4 完整错误分类（含提交重试退避 1s/4s/16s）、reparse 端点、启动对账（恢复轮询 / 重新触发两分支）。

**架构：** `MinerUError` 增加 `category`（§10.4 错误码）与 `retryable` 属性——Provider 内部按 HTTP 状态码 + 业务 code/msg 分类；编排层 `except` 按 `ParseValidationError → incomplete`、`MinerUError → e.category`、其余 → `internal_error` 分发；提交重试放编排层 `_submit_with_retry`（provider-agnostic，FakeProvider 可注入时序）；reparse 端点重置状态字段后 BackgroundTask 重走全流程；启动对账挂 lifespan，非终态文件分恢复轮询（存量 batch_id 续查）与重新触发（parse_file）两分支。

**技术栈：** Python 3.11 / FastAPI lifespan / httpx MockTransport / pytest

**规格：** docs/m1-design.md §10.3（状态机/对账，唯一权威）、§10.4（三类兜底逐字）、§10.5（R1–R4）、§5.3（reparse 端点 409 语义）。issue #9 验收四条。执行者两份都读。

**前置事实：** main = 53c809a。已存在：ingest 的 parse_file/_poll_loop（M1-2 最小失败 internal_error 兜底）、SSE 埋点（failed 事件四处发布）、`store_chunks_and_images`、FakeProvider（submit_error/poll_states/download_error 注入）、`_collect_frames` 手动 ASGI 测试基建、BackgroundTask 上传接线。本分支 `yanheng799/m1-6-fallbacks-reconcile`。

## 全局约束

- 错误码全集（§10.4/issue 逐字）：`submit_failed`（网络/5xx/429 重试耗尽，retryable）、`auth_failed`（401/token 无效，不重试）、`param_error`、`file_too_large`、`page_limit_exceeded`、`quota_exceeded`、`poll_timeout`（超 max_poll_seconds 默认 1800，不提供手动 resume）、`mineru_failed`、`incomplete`（R1/R2 校验失败，retryable）、`internal_error`。均透传 err_msg 与 trace_id 入 parse_error_message。
- 提交重试逐字：指数退避重试 3 次（1s/4s/16s）——总尝试 4 次，仍败 → `submit_failed`。
- SSE `file.parse.failed` 事件的 retryable 属性改按错误码判定（M1-5 是恒 True）：submit_failed/incomplete/poll_timeout/internal_error → True；auth_failed/param_error/file_too_large/page_limit_exceeded/quota_exceeded/mineru_failed → False。
- reparse 语义（§5.3）：目标非 failed → 409 `parse_not_failed`；failed → 状态重置 pending 重走全流程（新 batch_id 在 submit 后天然覆写）。
- 对账裁决逐字（§10.3）：uploaded/submitted/parsing（必然已有 batch_id）→ 恢复轮询不动 MinerU 侧任务；pending → 重新触发全流程；completed/failed → 跳过。
- SQL 只在 repositories（D15）；DB 操作经 asyncio.to_thread；publish 只在协程体内。
- 提交信息中文 conventional commits，带（M1-6 #9）。

## 关键设计裁决（规格未定死处的实现决定）

1. **MinerUError 分类属性**：`MinerUError(message, *, code=None, trace_id=None, batch_id=None, category="internal_error", retryable=False)`——Provider `_unwrap` 按 HTTP 状态码分类：401/403 → `auth_failed`（不重试）；429/5xx → `submit_failed`（retryable=True，编排层重试）；其余 4xx → `param_error`。`httpx.HTTPError`（网络层）→ `submit_failed`（retryable=True）。
2. **业务 code 分类表**：官方未公开完整码表（设计仅核实端点不核实码表）——模块常量 `CODE_CATEGORY_MAP = {40100: "auth_failed"}`（官方文档示例值）+ msg 关键词兜底（quota/额度 → quota_exceeded；too large/大小 → file_too_large；page/页数 → page_limit_exceeded；token/auth/鉴权 → auth_failed）；未匹配的业务 code → `param_error`（透传 err_msg + trace_id 便于排查）。真实码表复核归 M1 验收（用户真 token 验证）。
3. **重试放编排层**：`_submit_with_retry(app, provider, path, filename, options)`——捕获 `MinerUError` 且 `retryable=True` 时按 `submit_retry_base_seconds`（Settings 新字段，默认 1.0；测试注入 0.01）× 4^i 退避，共 3 次重试；耗尽 → 不再捕获（自然落 failed(submit_failed)）。退避参数：`SUBMIT_RETRY_DELAYS = (1, 4, 16)` 语义 = base × (1, 4, 16)。
4. **编排 except 分类分发**：`ParseValidationError → incomplete`；`MinerUError → e.category`（含 batch_id 落库既有逻辑）；其余异常 → `internal_error`。
5. **入库前清残留**（M1-3 审查延后项收口）：`parse_file` 在 `store_chunks_and_images` 之前 `delete_by_file`（chunks + images）——任何重新解析路径（reparse/对账重新触发）都安全，杜绝 UNIQUE 撞库。
6. **启动对账实现**：`reconcile_on_startup(app)` 同步扫描（create_task 前的查库）+ 每文件一个 `asyncio.create_task`；挂 FastAPI lifespan（app 启动时执行）。恢复轮询分支 = 新函数 `resume_polling(app, row)`：拿项目锁 → token 检查 → 直接 `_poll_loop(存量 batch_id)`（不 submit），异常兜底 failed；pending 分支 = `create_task(parse_file(...))`（内部等锁/重新触发，遗弃 waiting-file batch 不耗额度——§10.3）。
7. **SSE failed 事件 retryable 判定**：`_failed_payload` 加 retryable 参数；错误码→retryable 映射按全局约束表；埋点调用处传入分类码即可（retryable 由映射函数统一计算）。
8. **对账的 SSE**：恢复轮询/重新触发走既有埋点（订阅者自然收到）；对账本身不发事件。

## 审查重点（Review Focus）

1. **重试耗尽后的错误码**：4 次尝试全败 → 必须是 `submit_failed`（不是 internal_error），且 batch_id（若申请成功过）落库（任务 2 测试）。
2. **恢复轮询失败**（存量 batch_id 已失效 / poll 抛错）→ 兜底 failed 且错误码正确，不得协程裸崩（任务 4 测试）。
3. **reparse 竞态**：目标在途（uploaded 等）时 reparse → 409（非 failed 判定覆盖所有非终态）；重置字段后旧 SSE 事件不重放（pending 不触发 connected 之外的补发）（任务 3 测试）。
4. **对账幂等**：lifespan 重复触发（测试内多次调用）或文件在对账与解析竞争中迁移 → 不崩、锁互斥保证不双跑（任务 4 测试）。
5. **退避时序**：3 次重试间隔 1×/4×/16× base，总尝试 4 次；注入 base=0.01 时实际间隔 ≈0.01/0.04/0.16s（±50% 容差）（任务 2 测试，验收 4）。

---

### 任务 1：MinerUError 分类升级 + Provider HTTP/code 分类

**文件：**
- 修改：`src/solution_writer/parser/mineru.py`
- 测试：`tests/test_parser_mineru.py`（追加）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_parser_mineru.py`）**

```python
def test_submit_http_401_is_auth_failed(tmp_path):
    def handler(request):
        return httpx.Response(401, json={"code": 401, "msg": "unauthorized"})

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "auth_failed" and ei.value.retryable is False


def test_submit_http_500_is_retryable_submit_failed(tmp_path):
    def handler(request):
        return httpx.Response(500)

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "submit_failed" and ei.value.retryable is True


def test_submit_429_is_retryable(tmp_path):
    def handler(request):
        return httpx.Response(429)

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "submit_failed" and ei.value.retryable is True


def test_submit_code_40100_maps_auth(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"code": 40100, "msg": "token 无效", "trace_id": "t"})

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "auth_failed" and ei.value.trace_id == "t"


def test_submit_msg_keyword_quota_maps_quota(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"code": 90001, "msg": "每日额度已用尽（quota）"})

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "quota_exceeded" and ei.value.retryable is False


def test_unknown_business_code_maps_param(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"code": 77777, "msg": "神秘错误"})

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "param_error"
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_parser_mineru.py -q -k "auth or retryable or quota or param"`
预期：FAIL（`MinerUError` 无 category/retryable 属性）

- [ ] **步骤 3：实现分类**

`mineru.py`：

```python
CODE_CATEGORY_MAP = {40100: "auth_failed"}
_KEYWORD_CATEGORIES = (("quota", "额度", "quota_exceeded"),
                       ("too large", "大小超限", "file_too_large"),
                       ("page", "页数", "page_limit_exceeded"),
                       ("token", "auth", "鉴权", "auth_failed"))

class MinerUError(Exception):
    """category 为 §10.4 错误码；retryable=True 的 submit_failed 由编排层重试。"""
    def __init__(self, message, *, code=None, trace_id=None, batch_id=None,
                 category="internal_error", retryable=False): ...
```

- `_unwrap(resp, batch_id)`：先 `resp.raise_for_status()`（`httpx.HTTPError` → `submit_failed`/retryable=True）；HTTP 401/403 → `auth_failed`；HTTP 429/5xx → `submit_failed`（retryable=True）；其余 4xx → `param_error`。业务 code≠0：查 `CODE_CATEGORY_MAP` → msg 关键词兜底 → 默认 `param_error`；均 retryable=False。
- `classify_message(msg: str) -> str`：关键词兜底独立函数供测试复用。
- 注意既有测试 `test_submit_code_nonzero_raises` 断言 `batch_id is None`/`trace_id`——新签名保持兼容（默认值不变）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_parser_mineru.py -q`
预期：全绿（既有 17 + 新增 6）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: MinerUError 分类属性与 Provider HTTP/code 分类（M1-6 #9）"
```

---

### 任务 2：编排分类分发 + 提交重试退避（验收 1/4）

**文件：**
- 修改：`src/solution_writer/services/ingest.py`
- 修改：`src/solution_writer/config.py`（Settings 加 `submit_retry_base_seconds: float = 1.0`）
- 测试：`tests/test_ingest.py`（追加）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_ingest.py`）**

```python
def test_submit_retry_exhausted_fails_submit_failed(make_app):
    # 验收 1：提交失败重试耗尽 → failed(submit_failed)，全程 retryable 网络错误
    import httpx as _hx
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("网络超时", category="submit_failed",
                                                 retryable=True))
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "submit_failed"
    assert fake.submit_calls == ["a.pdf"] * 4            # 初始 + 3 次重试


def test_retry_timing_matches_backoff(make_app):
    # 验收 4：退避时序 1×/4×/16× base（注入 base=0.01 → 0.01/0.04/0.16，±50% 容差）
    import time
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("网络超时", category="submit_failed",
                                                 retryable=True))
    stamps: list[float] = []
    real_submit = FakeProvider.submit

    async def timed_submit(self, file_path, filename, options):
        stamps.append(time.monotonic())
        return await real_submit(self, file_path, filename, options)

    fake.submit = timed_submit.__get__(fake, FakeProvider)  # type: ignore[method-assign]
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app, fid))
    gaps = [stamps[i + 1] - stamps[i] for i in range(3)]
    expected = [0.01, 0.04, 0.16]
    for gap, exp in zip(gaps, expected):
        assert exp * 0.5 <= gap <= exp * 1.5 + 0.05, (gaps, expected)


def test_retryable_error_then_success_parses(make_app):
    # 前两次网络错、第三次成功 → 解析走完（FakeProvider 需顺序错误脚本）
    from solution_writer.parser.mineru import MinerUError
    errors = [MinerUError("e1", category="submit_failed", retryable=True),
              MinerUError("e2", category="submit_failed", retryable=True)]
    fake = FakeProvider()
    real_submit = FakeProvider.submit

    async def flaky_submit(self, file_path, filename, options):
        if errors:
            raise errors.pop(0)
        return await real_submit(self, file_path, filename, options)

    fake.submit = flaky_submit.__get__(fake, FakeProvider)  # type: ignore[method-assign]
    app, fid = _setup(make_app, fake, submit_retry_base_seconds=0.01)
    asyncio.run(parse_file(app, fid))
    assert FileRepo(app.state.db).get(fid)["parse_status"] == "completed"


def test_auth_failure_no_retry(make_app):
    # auth_failed 不重试：仅 1 次尝试
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider(submit_error=MinerUError("token 无效", category="auth_failed",
                                                 retryable=False))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_error_code"] == "auth_failed"
    assert len(fake.submit_calls) == 1


def test_zip_missing_full_md_fails_incomplete(make_app):
    # 验收 1：zip 缺 full.md → failed(incomplete)（§10.4 场景③ R1 必需项缺失）
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip())       # download 阶段：坏 zip 触发
    # 构造缺 full.md 的 zip：extra_entries 无法删除默认 full.md——直接用坏字节
    fake2 = FakeProvider(download_error=ParseValidationError("结果包缺少 full.md"))
    app, fid = _setup(make_app, fake2)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "incomplete"
```

（`_setup` 需透传新 Settings 字段——现有 `**overrides` 已支持。测试文件头补 `from solution_writer.parser.mineru import ParseValidationError` 若未导入。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_ingest.py -q -k "retry or incomplete or auth_failure"`
预期：FAIL（无重试逻辑——submit_failed 走 internal_error；Settings 无该字段）

- [ ] **步骤 3：实现编排分类与重试**

`config.py`：Settings 加 `submit_retry_base_seconds: float = 1.0`。

`ingest.py`：

```python
import asyncio
from solution_writer.parser.mineru import MinerUError, ParseValidationError

_SUBMIT_RETRIES = 3
_SUBMIT_RETRY_FACTOR = 4.0        # 1s/4s/16s（base=1.0 时，§10.4 逐字）

_RETRYABLE = {"submit_failed", "incomplete", "poll_timeout", "internal_error"}
# ↑ SSE retryable 判定表（全局约束）；_failed_payload 改收 code，retryable 由 code in _RETRYABLE 计算

async def _submit_with_retry(app, provider, path, filename, options):
    base = app.state.settings.submit_retry_base_seconds
    for attempt in range(_SUBMIT_RETRIES + 1):
        try:
            return await provider.submit(path, filename, options)
        except MinerUError as e:
            if not e.retryable or attempt == _SUBMIT_RETRIES:
                raise
            await asyncio.sleep(base * (_SUBMIT_RETRY_FACTOR ** attempt))
```

- `parse_file`：`batch_id = await _submit_with_retry(app, provider, ...)`。
- except 分发（替换现 `internal_error` 固定码）：

```python
        except ParseValidationError as e:            # §10.4 场景③：R1/R2 必需项缺失
            code, msg = "incomplete", str(e)
        except MinerUError as e:
            code, msg = e.category, str(e)
        except Exception as e:  # noqa: BLE001
            code, msg = "internal_error", str(e) or type(e).__name__
        fields = {"parse_status": "failed", "parse_error_code": code,
                  "parse_error_message": msg, "parse_finished_at": utc_now()}
        bid = getattr(e, "batch_id", None)
        if bid:
            fields["mineru_batch_id"] = bid
        await asyncio.to_thread(repo.update, file_id, **fields)
        publish(app, pid, "file.parse.failed", _failed_payload(file_id, code, msg))
```

- `_failed_payload(file_id, code, message)`：retryable 改 `code in _RETRYABLE`（SSE 埋点其余调用处签名不变）。
- `_load_middle` 位置修正：移到 `_PARSE_OPTIONS` 定义之前存在的空行问题（实现者自查 lint）。
- **入库前清残留**（裁决 5）：DONE 分支 `store_chunks_and_images` 之前 `ChunkRepo(app.state.db).delete_by_file(file_id)` + `ImageRepo` 新增 `delete_by_file`（repository 加一条 DELETE SQL）。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_ingest.py tests/test_parser_mineru.py -q`
预期：全绿（含既有 149）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: 编排错误分类分发与提交重试退避（1s/4s/16s）（M1-6 #9）"
```

---

### 任务 3：reparse 端点（验收 3）

**文件：**
- 修改：`src/solution_writer/api/files.py`（新增 `POST /{file_id}/reparse`）
- 修改：`src/solution_writer/repositories/images.py`（`delete_by_file` 若任务 2 未加）
- 测试：`tests/test_files_api.py`（追加）

- [ ] **步骤 1：编写失败测试（追加到 `tests/test_files_api.py`）**

```python
def test_reparse_failed_file_202_resets(make_app):
    from tests.fakes import FakeProvider
    from tests.test_ingest import _add_file, parse_file  # 复用 helper（见实现者注意）
    fake = FakeProvider(submit_error=RuntimeError("第一次失败"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid = _add_file(app, pid)
    asyncio.run(parse_file(app, fid))
    assert FileRepo(app.state.db).get(fid)["parse_status"] == "failed"

    fake._submit_error = None
    resp = client.post(f"/api/projects/{pid}/files/{fid}/reparse")
    assert resp.status_code == 202
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "pending"              # TestClient 等待 background 完成→completed
    assert row["parse_error_code"] is None


def test_reparse_non_failed_409(make_app):
    # 验收 3：目标非 failed → 409 parse_not_failed（pending/completed/在途全覆盖）
    from tests.test_ingest import _add_file
    app = make_app()
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid_pending = _add_file(app, pid, "a.pdf")
    assert client.post(f"/api/projects/{pid}/files/{fid_pending}/reparse").status_code == 409
    fid_done = _add_file(app, pid, "b.pdf", status="completed")
    resp = client.post(f"/api/projects/{pid}/files/{fid_done}/reparse")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "parse_not_failed"
    fid_up = _add_file(app, pid, "c.pdf", status="uploaded")
    assert client.post(f"/api/projects/{pid}/files/{fid_up}/reparse").status_code == 409


def test_reparse_missing_404(make_app):
    client = TestClient(make_app())
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files/missing/reparse")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "file_not_found"
```

（`asyncio` import 补文件头；`_add_file` 从 test_ingest 复用——若循环 import 风险，把 `_add_file` 上移到 `tests/conftest.py` 作公共 fixture/helper，两个测试文件改引用。**实现者裁决点**：上移 conftest 是干净解法。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_files_api.py -q -k reparse`
预期：FAIL（404 route not found）

- [ ] **步骤 3：实现 reparse 路由**

`api/files.py` 追加：

```python
@router.post("/{file_id}/reparse", status_code=202)
def reparse_file(project_id, file_id, request: Request, db, settings) -> JSONResponse:
    _require_project(db, project_id)
    row = FileRepo(db).get(file_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "file_not_found", f"文件不存在: {file_id}")
    if row["parse_status"] != "failed":                  # §5.3：仅 failed 可重解析
        raise ApiError(409, "parse_not_failed", "仅 failed 状态可重新解析")
    FileRepo(db).update(file_id, parse_status="pending", parse_error_code=None,
                        parse_error_message=None, markdown_path=None,
                        middle_json_path=None, full_zip_url=None)
    return JSONResponse(status_code=202,
                        background=BackgroundTask(schedule_parse, request.app, file_id))
```

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_files_api.py -q`
预期：全绿

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: POST /files/{fid}/reparse——failed 重走全流程与 409 语义（M1-6 #9）"
```

---

### 任务 4：启动对账（验收 2）

**文件：**
- 修改：`src/solution_writer/services/ingest.py`（`reconcile_on_startup` + `resume_polling`）
- 修改：`src/solution_writer/main.py`（lifespan 挂接）
- 测试：`tests/test_reconcile.py`

- [ ] **步骤 1：编写失败测试 `tests/test_reconcile.py`**

```python
"""启动对账测试（docs/m1-design.md §10.3；验收 2 两分支）。"""
import asyncio

from fastapi.testclient import TestClient

from solution_writer.repositories.files import FileRepo
from solution_writer.services.ingest import reconcile_on_startup
from tests.fakes import FakeProvider, make_parsed_zip
from tests.test_sse_endpoint import _add_file


def test_resume_polling_branch_uses_existing_batch(make_app):
    # uploaded+batch_id → 恢复轮询（不 submit），直接拉到 DONE → completed
    fake = FakeProvider(poll_states=[(ProviderState.DONE, "done")])
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.db).update(fid, parse_status="parsing", mineru_batch_id="old-batch")
    asyncio.run(reconcile_on_startup(app))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"
    assert fake.submit_calls == []                        # 不重新提交（§10.3 不耗额度）


def test_pending_branch_retriggers(make_app):
    # pending → 重新触发全流程（新 submit），遗弃旧 batch 不恢复
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机内容，充分成块。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.db).update(fid, mineru_batch_id="abandoned")   # pending + 旧 batch
    asyncio.run(reconcile_on_startup(app))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"
    assert len(fake.submit_calls) == 1                    # 重新触发（新 batch_id 覆写）


def test_terminal_files_skipped(make_app):
    fake = FakeProvider()
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.db).create("P")["id"]
    _add_file(app, pid, "f1", status="completed")
    _add_file(app, pid, "f2", status="failed")
    asyncio.run(reconcile_on_startup(app))
    assert fake.submit_calls == []                        # 终态跳过


def test_resume_poll_failure_fails_gracefully(make_app):
    # 审查重点 2：恢复轮询中 poll 抛错 → 兜底 failed，不裸崩
    from solution_writer.parser.base import ProviderState
    from solution_writer.parser.mineru import MinerUError
    fake = FakeProvider()
    async def broken_poll(tid):
        raise MinerUError("batch 已失效", category="param_error")
    fake.poll = broken_poll
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok")
    pid = ProjectRepo(app.state.db).create("P")["id"]
    fid = _add_file(app, pid)
    FileRepo(app.state.db).update(fid, parse_status="uploaded", mineru_batch_id="dead")
    asyncio.run(reconcile_on_startup(app))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "failed"
    assert row["parse_error_code"] == "param_error"


def test_lifespan_runs_reconcile(tmp_path):
    # lifespan 集成：with TestClient 启动即对账（pending 文件被重新触发）
    fake = FakeProvider(zip_bytes=make_parsed_zip(md="# 标题\n\n内容充分成块若干。"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    pid = ProjectRepo(app.state.db).create("P")["id"]
    fid = _add_file(app, pid)                             # pending
    with TestClient(app) as client:                       # lifespan 启动 → 对账
        import time
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if FileRepo(app.state.db).get(fid)["parse_status"] == "completed":
                break
            time.sleep(0.01)
    assert FileRepo(app.state.db).get(fid)["parse_status"] == "completed"
```

（测试文件头补 `from solution_writer.parser.base import ProviderState`、`from solution_writer.repositories.projects import ProjectRepo`。）

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_reconcile.py -q`
预期：FAIL（`reconcile_on_startup` 不存在；lifespan 未挂接）

- [ ] **步骤 3：实现对账**

`ingest.py` 追加：

```python
_NON_TERMINAL = ("uploaded", "submitted", "parsing")

def reconcile_on_startup(app) -> None:
    """启动对账（§10.3）：非终态文件按迁移表唯一裁决分派。

    uploaded/submitted/parsing → 恢复轮询（存量 batch_id 续查，不耗额度）；
    pending → 重新触发全流程（竞争项目锁）；completed/failed → 跳过。
    幂等：重复调用安全（终态/在途文件被 parse_file/resume 的状态检查跳过）。
    """
    rows = FileRepo(app.state.db).list_by_project_all()   # repository 新增全表查询
    for row in rows:
        if row["parse_status"] in _NON_TERMINAL:
            asyncio.create_task(resume_polling(app, row))
        elif row["parse_status"] == "pending":
            asyncio.create_task(parse_file(app, row["id"]))

async def resume_polling(app, row) -> None:
    file_id = row["id"]
    repo = FileRepo(app.state.db)
    async with get_project_lock(app, row["project_id"]):
        cur = await asyncio.to_thread(repo.get, file_id)
        if cur["parse_status"] not in _NON_TERMINAL:
            return                                        # 对账竞争中已迁移/终态
        settings = app.state.settings
        if not settings.mineru_api_token:
            msg = "MINERU_API_TOKEN 未配置：在 .env 配置后可重新解析"
            await asyncio.to_thread(repo.update, file_id, parse_status="failed",
                                    parse_error_code="parse_unavailable",
                                    parse_error_message=msg, parse_finished_at=utc_now())
            publish(app, row["project_id"], "file.parse.failed",
                    _failed_payload(file_id, "parse_unavailable", msg))
            return
        provider = app.state.parser_provider_factory()
        try:
            await _poll_loop(app, provider, cur["mineru_batch_id"], file_id, cur)
        except Exception as e:  # noqa: BLE001
            code = e.category if isinstance(e, MinerUError) else "internal_error"
            msg = str(e) or type(e).__name__
            await asyncio.to_thread(repo.update, file_id, parse_status="failed",
                                    parse_error_code=code, parse_error_message=msg,
                                    parse_finished_at=utc_now())
            publish(app, row["project_id"], "file.parse.failed",
                    _failed_payload(file_id, code, msg))
```

`repositories/files.py` 加 `list_by_project_all()`（`SELECT * FROM source_files ORDER BY rowid`——命名可商榷，语义=全部文件的扫描；`repositories/images.py` 若缺 `delete_by_file` 同步补）。

`main.py` create_app 挂 lifespan：

```python
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        reconcile_on_startup(app)                         # §10.3 启动对账
        yield

    app = FastAPI(..., lifespan=lifespan)
```

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_reconcile.py -q && uv run pytest -q`
预期：新 5 passed；全套件绿（注意既有测试用无 with 的 TestClient——lifespan 不触发，不受影响）

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: 启动对账——恢复轮询/重新触发两分支与 lifespan 挂接（M1-6 #9）"
```

---

### 任务 5：收尾（全量回归 + 真实验证说明）

- [ ] **步骤 1：全量验证**

```bash
uv run pytest -q && uv run ruff check src tests scripts
```

预期：全绿、lint 干净。

- [ ] **步骤 2：真实验证说明（用户执行，随 PR 描述交付）**

用户持真 token：上传后中断进程（Ctrl-C）→ 重启 → 观察 `GET /files/{fid}` 从 parsing 恢复推进；配错 token 上传 → failed(auth_failed) → 修正后 reparse → completed。此步骤不由本计划自动完成。

---

## 自检记录

- **规格覆盖度**：§10.4 场景①（任务 1 分类 + 任务 2 重试）、场景② poll_timeout（已有，任务 2 分类接入）、场景③ incomplete（任务 2 ParseValidationError 分发）、错误码全集（任务 1/2）、§10.3 对账（任务 4）、reparse（任务 3）、入库清残留（任务 2 裁决 5）、SSE retryable 判定（任务 2）。issue 验收 1（任务 2）、2（任务 4）、3（任务 3）、4（任务 2 时序测试）。§10.5 R1–R4 已在 M1-2/3 交付（R1/R2 extract、R3 degraded、R4 尽力），本切片仅接错误分类。✓
- **步骤扫描**：分类规则逐字（裁决 1/2）、重试算法逐字（裁决 3）、对账分支逐字（§10.3）；函数体留给实现者。✓
- **类型一致性**：`MinerUError.category/retryable`（任务 1 定义，任务 2/4 消费）；`_submit_with_retry`（任务 2 定义，parse_file 消费）；`_failed_payload(file_id, code, message)`（M1-5 已有，签名不变 retryable 改计算）；`reconcile_on_startup(app)` / `resume_polling(app, row)`（任务 4 定义，lifespan/测试消费）；`_add_file`（上移 conftest 后 tasks 2/3/4 统一引用——任务 3 实现者裁决点）。✓
- **审查重点**：五条分别钉在任务 2（重试耗尽错误码/batch_id、退避时序）、任务 4（恢复失败兜底、对账幂等）、任务 3（reparse 竞态覆盖非终态）。✓
- **比例**：计划 ≈ 规格 §10.3/§10.4 相关部分 1.6 倍。✓
