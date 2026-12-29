"""解析编排：上传 → Provider → 轮询 → 下载校验 → 落库（docs/m1-design.md §10）。

- 项目级 asyncio.Lock 互斥（D26）：同一项目同时最多一个文件在解析，其余等锁。
- 状态迁移唯一权威：§10.3 迁移表；uploaded = PUT 完成（submit 返回后即置）。
- DB 操作经 asyncio.to_thread 走 FileRepo（§7.3，threading.local 连接）。
- M1-2 最小失败处理（issue #5）：Python 异常 → internal_error；FAILED state →
  mineru_failed；轮询超时 → poll_timeout；token 缺失 → parse_unavailable。
  完整错误分类与网络重试在 M1-6。
"""

import asyncio
import json
from pathlib import Path

from solution_writer.db import utc_now
from solution_writer.domain.models import RESUMABLE_STATUSES, RETRYABLE_PARSE_CODES
from solution_writer.events import publish
from solution_writer.parser.base import (
    ParseOptions,
    ParsePollResult,
    ProviderState,
)
from solution_writer.parser.mineru import MinerUError, ParseValidationError
from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.images import ImageRepo
from solution_writer.services.chunking import chunk_document
from solution_writer.services.ingest_store import store_chunks_and_images


def _load_middle(parsed_dir: Path) -> dict | None:
    """读 middle.json（防御：缺失/非 JSON/非 dict → None，页码整体置空）。"""
    p = parsed_dir / "middle.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None

#: §10.1 默认解析参数（is_ocr 交由 MinerU 自动识别，不传）
_PARSE_OPTIONS: ParseOptions = {"model_version": "vlm", "language": "ch",
                                "enable_formula": True, "enable_table": True}

#: ProviderState.QUEUED 时按 MinerU 原始 state 的本地迁移（§10.3 映射行）
_QUEUED_TRANSITIONS = {"uploading": "submitted", "pending": "submitted"}

#: §10.4 提交重试：退避 base × 4^n（base=1s → 1s/4s/16s），重试 3 次（总尝试 4）
_SUBMIT_RETRIES = 3
_SUBMIT_RETRY_FACTOR = 4.0

#: SSE file.parse.failed 的 retryable 判定（§10.4 + §10.1：parse_unavailable 配置
#: token 后 reparse 即可，语义可重试）
RETRYABLE_PARSE_CODES = {"submit_failed", "incomplete", "poll_timeout", "internal_error",
                    "parse_unavailable"}


def _failed_payload(file_id: str, code: str, message: str) -> dict:
    """§6.2 file.parse.failed payload；retryable 按 §10.4 错误码判定。"""
    return {"file_id": file_id, "parse_error_code": code,
            "parse_error_message": message, "retryable": code in RETRYABLE_PARSE_CODES}


async def _submit_with_retry(app, provider, path, filename, options) -> str:
    """§10.4 场景①：retryable 网络错误按 base × 4^n 退避重试 3 次，耗尽即抛
    （编排层 except 按 MinerUError.category 落 submit_failed）。"""
    base = app.state.settings.submit_retry_base_seconds
    for attempt in range(_SUBMIT_RETRIES + 1):
        try:
            return await provider.submit(path, filename, options)
        except MinerUError as e:
            if not e.retryable or attempt == _SUBMIT_RETRIES:
                raise
            await asyncio.sleep(base * (_SUBMIT_RETRY_FACTOR ** attempt))
    raise AssertionError("unreachable")


def get_project_lock(app, project_id: str) -> asyncio.Lock:
    """按项目取锁；事件循环单线程内 get-or-create，dict 写无竞争。"""
    lock = app.state.project_locks.get(project_id)
    if lock is None:
        lock = app.state.project_locks[project_id] = asyncio.Lock()
    return lock


def _clear_stored_artifacts(db, file_id: str) -> None:
    """清残留切块与图片（重新解析前；chunks 级联清 FTS，触发器同步）。"""
    ChunkRepo(db).delete_by_file(file_id)
    ImageRepo(db).delete_by_file(file_id)


def next_parse_status(current: str, result: ParsePollResult) -> str | None:
    """迁移表纯函数：返回应迁入的状态，None = 不迁移（§10.3）。

    - RUNNING → parsing（已 parsing 则 None）
    - QUEUED + uploading/pending → submitted（仅从 uploaded）
    - QUEUED + waiting-file → None（本地已 uploaded，幂等确认）
    """
    if result.state is ProviderState.RUNNING:
        return "parsing" if current != "parsing" else None
    if result.state is ProviderState.QUEUED and result.detail_state in _QUEUED_TRANSITIONS:
        return "submitted" if current == "uploaded" else None
    return None


async def parse_file(app, file_id: str) -> None:
    """单文件解析编排：拿锁 → token 检查 → submit → 轮询 → 下载校验 → 终态落库。

    SSE 埋点（§6.2）：publish 只在协程体内调用（asyncio.Queue 非线程安全）。
    """
    settings = app.state.settings
    repo = FileRepo(app.state.db)
    row = await asyncio.to_thread(repo.get, file_id)
    async with get_project_lock(app, row["project_id"]):
        row = await asyncio.to_thread(repo.get, file_id)
        pid = row["project_id"]
        if row["parse_status"] != "pending":
            return                                   # 幂等：completed/failed/在途均跳过
        if not settings.mineru_api_token:            # §10.1
            msg = "MINERU_API_TOKEN 未配置：在 .env 配置后可重新解析"
            await asyncio.to_thread(repo.update, file_id,
                                    parse_status="failed",
                                    parse_error_code="parse_unavailable",
                                    parse_error_message=msg,
                                    parse_finished_at=utc_now())
            publish(app, pid, "file.parse.failed",
                    _failed_payload(file_id, "parse_unavailable", msg))
            return
        await asyncio.to_thread(repo.update, file_id, parse_started_at=utc_now())
        provider = app.state.parser_provider_factory()
        try:
            batch_id = await _submit_with_retry(app, provider, Path(row["stored_path"]),
                                                row["original_filename"], _PARSE_OPTIONS)
            await asyncio.to_thread(repo.update, file_id, mineru_batch_id=batch_id,
                                    parse_status="uploaded")
            publish(app, pid, "file.parse.status",
                    {"file_id": file_id, "parse_status": "uploaded",
                     "original_filename": row["original_filename"]})
            await _poll_loop(app, provider, batch_id, file_id, row)
        except ParseValidationError as e:            # §10.4 场景③：R1/R2 必需项缺失
            code, msg = "incomplete", str(e)
            await _record_failure(app, repo, pid, file_id, code, msg)
        except MinerUError as e:                     # §10.4 分类（Provider 内部产生）
            code, msg = e.category, str(e)
            fields = {"parse_status": "failed", "parse_error_code": code,
                      "parse_error_message": msg, "parse_finished_at": utc_now()}
            if e.batch_id:
                fields["mineru_batch_id"] = e.batch_id   # PUT 失败场景：申请已成功，落库
            await asyncio.to_thread(repo.update, file_id, **fields)
            publish(app, pid, "file.parse.failed", _failed_payload(file_id, code, msg))
        except Exception as e:  # noqa: BLE001 — 兜底：未预期异常
            await _record_failure(app, repo, pid, file_id, "internal_error",
                                  str(e) or type(e).__name__)


async def _record_failure(app, repo, pid, file_id, code, msg) -> None:
    """failed 落库 + SSE failed 事件（M1-6 分类分发共用出口）。"""
    await asyncio.to_thread(repo.update, file_id,
                            parse_status="failed", parse_error_code=code,
                            parse_error_message=msg, parse_finished_at=utc_now())
    publish(app, pid, "file.parse.failed", _failed_payload(file_id, code, msg))


async def _poll_loop(app, provider, batch_id, file_id, row) -> None:
    """轮询循环：间隔 3s 起 ×1.5 封顶 15s，超 max_poll_seconds 置 poll_timeout。"""
    settings = app.state.settings
    repo = FileRepo(app.state.db)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + settings.max_poll_seconds
    interval = settings.poll_base_interval
    current = "uploaded"
    while True:
        result = await provider.poll(batch_id)
        if result.state is ProviderState.DONE:
            if not result.zip_url:                   # Provider 契约破坏防御
                raise MinerUError("DONE 但缺少 zip_url", batch_id=batch_id)
            await asyncio.to_thread(repo.update, file_id, full_zip_url=result.zip_url)
            parsed_dir = Path(row["stored_path"]).parent / "parsed"
            await provider.download(result.zip_url, parsed_dir)   # 内部 R1/R2 校验
            if not (parsed_dir / "full.md").is_file():            # 防契约破坏/落盘失败
                raise MinerUError("解包后 full.md 缺失", batch_id=batch_id)
            # 切块入库（M1-3）：单事务 chunks+images（裁决 1——一个 to_thread 内完成）；
            # 入库前清残留（M1-6 裁决 5：reparse/对账重新触发路径防 UNIQUE 撞库）
            chunks, images_rows = await asyncio.to_thread(
                chunk_document, (parsed_dir / "full.md").read_text(encoding="utf-8"),
                _load_middle(parsed_dir), parsed_dir)
            await asyncio.to_thread(_clear_stored_artifacts, app.state.db, file_id)
            await asyncio.to_thread(store_chunks_and_images, app.state.db,
                                    row["project_id"], file_id, chunks, images_rows)
            has_middle = (parsed_dir / "middle.json").is_file()
            await asyncio.to_thread(repo.update, file_id,
                                    parse_status="completed",
                                    markdown_path=str(parsed_dir / "full.md"),
                                    middle_json_path=str(parsed_dir / "middle.json")
                                    if has_middle else None,
                                    parse_finished_at=utc_now())
            publish(app, row["project_id"], "file.parse.completed",
                    {"file_id": file_id, "chunk_count": len(chunks),
                     "image_count": len(images_rows), "degraded": not has_middle})
            return
        if result.state is ProviderState.FAILED:
            msg = result.error_message or "MinerU 解析失败"
            await asyncio.to_thread(repo.update, file_id,
                                    parse_status="failed",
                                    parse_error_code="mineru_failed",
                                    parse_error_message=msg,
                                    parse_finished_at=utc_now())
            publish(app, row["project_id"], "file.parse.failed",
                    _failed_payload(file_id, "mineru_failed", msg))
            return
        new_status = next_parse_status(current, result)
        if new_status and new_status != current:
            await asyncio.to_thread(repo.update, file_id, parse_status=new_status)
            current = new_status
            publish(app, row["project_id"], "file.parse.status",
                    {"file_id": file_id, "parse_status": new_status,
                     "original_filename": row["original_filename"]})
        if result.progress is not None:              # §6.2 progress（MinerU running 时提供）
            publish(app, row["project_id"], "file.parse.progress",
                    {"file_id": file_id,
                     "extracted_pages": result.progress.extracted_pages,
                     "total_pages": result.progress.total_pages})
        if loop.time() + interval >= deadline:       # 下一轮将越界 → 超时
            msg = f"轮询超过 {settings.max_poll_seconds}s 未到终态"
            await asyncio.to_thread(repo.update, file_id,
                                    parse_status="failed",
                                    parse_error_code="poll_timeout",
                                    parse_error_message=msg,
                                    parse_finished_at=utc_now())
            publish(app, row["project_id"], "file.parse.failed",
                    _failed_payload(file_id, "poll_timeout", msg))
            return
        await asyncio.sleep(interval)
        interval = min(interval * 1.5, 15.0)


async def schedule_parse(app, file_id: str) -> None:
    """BackgroundTask 入口：响应发送后后台运行完整解析编排。

    直接 await（而非 create_task）：BackgroundTask 在响应体发送后执行，
    客户端已收到 202；create_task 在 TestClient 请求级 portal 下会随
    portal 关闭被取消，await 在两种运行方式下语义一致。
    """
    await parse_file(app, file_id)


# ------------------------------------------------------------ 启动对账（§10.3）

def reconcile_on_startup(app) -> list[asyncio.Task]:
    """启动对账（§10.3 迁移表唯一裁决）：非终态文件分派——

    uploaded/submitted/parsing（必然已有 batch_id）→ 恢复轮询（存量 batch_id
    续查，不动 MinerU 侧任务、不重复消耗额度）；pending（未确认 PUT）→ 重新
    触发全流程（竞争项目锁，遗弃的 waiting-file batch 不耗额度）；终态跳过。
    幂等：重复调用安全（resume/parse_file 入口的状态检查跳过已迁移文件）。
    须在事件循环内调用（lifespan）；返回创建的任务供测试 await。
    """
    tasks: list[asyncio.Task] = []
    rows = FileRepo(app.state.db).list_all()
    for row in rows:
        if row["parse_status"] in RESUMABLE_STATUSES:
            tasks.append(asyncio.create_task(resume_polling(app, row)))
        elif row["parse_status"] == "pending":
            tasks.append(asyncio.create_task(parse_file(app, row["id"])))
    return tasks


async def resume_polling(app, row) -> None:
    """恢复轮询：拿锁后用存量 batch_id 续查（不 submit），失败兜底分类。"""
    file_id = row["id"]
    repo = FileRepo(app.state.db)
    async with get_project_lock(app, row["project_id"]):
        cur = await asyncio.to_thread(repo.get, file_id)
        if cur["parse_status"] not in RESUMABLE_STATUSES:
            return                                        # 对账竞争中已迁移/终态
        settings = app.state.settings
        if not settings.mineru_api_token:
            msg = "MINERU_API_TOKEN 未配置：在 .env 配置后可重新解析"
            await _record_failure(app, repo, row["project_id"], file_id,
                                  "parse_unavailable", msg)
            return
        provider = app.state.parser_provider_factory()
        try:
            await _poll_loop(app, provider, cur["mineru_batch_id"], file_id, cur)
        except MinerUError as e:
            await _record_failure(app, repo, row["project_id"], file_id,
                                  e.category, str(e))
        except Exception as e:  # noqa: BLE001 — 兜底：未预期异常
            await _record_failure(app, repo, row["project_id"], file_id,
                                  "internal_error", str(e) or type(e).__name__)
