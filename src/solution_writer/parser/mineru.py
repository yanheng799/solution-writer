"""MinerU 精准解析 Provider（docs/m1-design.md §10.2/§10.5/§10.6）。

MinerU 概念（batch_id/task_id）封装在本模块内，上层只见 provider_task_id
字符串（T-5）。zip 校验规则按 §10.5：R1/R2 必需（失败即拒绝），R3/R4 尽力
（middle.json 缺失 → degraded；图片引用悬空不校验）。
"""

import re
import zipfile
from pathlib import Path

import httpx

from solution_writer.config import Settings
from solution_writer.parser.base import (
    ParseOptions, ParsePollResult, ParseProgress, ProviderState,
)

__all__ = ["MinerUError", "MinerUProvider", "ParseValidationError", "extract_parsed_zip"]


class ParseValidationError(Exception):
    """zip 校验失败（R1/R2；R3/R4 尽力项不失败，§10.5）。"""


class MinerUError(Exception):
    """MinerU API 错误（code≠0 / HTTP 异常 / PUT 失败）。

    属性：code（业务码或 HTTP 状态码）、trace_id、batch_id——申请链接成功后
    失败的场景携带，编排层置 failed 时落库（issue #5「申请链接成功即落库」）。
    """

    def __init__(self, message: str, *, code: int | str | None = None,
                 trace_id: str | None = None, batch_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.trace_id = trace_id
        self.batch_id = batch_id


# ---------------------------------------------------------------- zip 校验（任务 2）

_TRAVERSAL_RE = re.compile(r"^[A-Za-z]:")


def _validate_entry_path(name: str) -> None:
    """防 zip 路径穿越（R2）：绝对路径 / '..' 段 / 反斜杠 / 盘符一律拒绝。"""
    if (name.startswith("/") or ".." in name.split("/") or "\\" in name
            or _TRAVERSAL_RE.match(name)):
        raise ParseValidationError(f"条目路径非法: {name}")


def extract_parsed_zip(zip_path: Path, dest_dir: Path) -> dict:
    """解包 MinerU 结果 zip 到 dest_dir（拍平），返回落盘路径字典。

    条目定位用 basename 策略（MinerU zip 内层目录 data/.../parsed/ 结构可能随
    版本变化，basename 最稳）：
    - full.md：basename 精确匹配；缺失或内容不合规 → ParseValidationError（R1）
    - middle.json：basename 匹配，找到才落盘；缺失属 degraded（R3 尽力）
    - images/<basename>：路径含 images 段的文件条目，全部落盘（R4 尽力）
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            md_entries = [n for n in names if n.split("/")[-1] == "full.md"]
            if not md_entries:
                raise ParseValidationError("结果包缺少 full.md")
            for n in names:
                _validate_entry_path(n)

            raw = zf.read(md_entries[0])
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise ParseValidationError("full.md 不是有效 UTF-8") from None
            if len("".join(text.split())) < 10:
                raise ParseValidationError("full.md 可见字符不足")

            (dest_dir / "full.md").write_text(text, encoding="utf-8")

            middle_path: str | None = None
            middle_entries = [n for n in names if n.split("/")[-1] == "middle.json"]
            if middle_entries:
                dest = dest_dir / "middle.json"
                dest.write_bytes(zf.read(middle_entries[0]))
                middle_path = str(dest)

            for n in names:
                parts = n.split("/")
                if "images" in parts[:-1] and not n.endswith("/"):
                    dest = dest_dir / "images" / parts[-1]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(n))

    except zipfile.BadZipFile:
        raise ParseValidationError("结果包不是有效 zip") from None

    return {"markdown_path": str(dest_dir / "full.md"), "middle_json_path": middle_path}


# ---------------------------------------------------- Provider（HTTP 调用链，§10.2）

# 超时基线（§10.2，对齐官方 SDK）：普通请求 30s（读 120s）、上传 300s、下载 300s
_TIMEOUT_API = httpx.Timeout(30.0, read=120.0)
_TIMEOUT_UPLOAD = httpx.Timeout(30.0, read=120.0, write=300.0)
_TIMEOUT_DOWNLOAD = httpx.Timeout(30.0, read=300.0)

_STATE_MAP: dict[str, ProviderState] = {
    "waiting-file": ProviderState.QUEUED,
    "uploading": ProviderState.QUEUED,
    "pending": ProviderState.QUEUED,
    "running": ProviderState.RUNNING,
    "converting": ProviderState.RUNNING,
    "done": ProviderState.DONE,
    "failed": ProviderState.FAILED,
}


class MinerUProvider:
    """ParserProvider 的 MinerU 实现（单文件单 batch，§5.3 被否项②）。

    client 参数仅供测试注入 MockTransport；生产为 None 时每方法内自建
    AsyncClient（Provider 无状态，无需 aclose）。
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._settings.mineru_api_token}"}

    def _unwrap(self, resp: httpx.Response, *, batch_id: str | None = None) -> dict:
        """业务包裹解包：code≠0 即错误（§10.2）；返回 data。"""
        try:
            resp.raise_for_status()
            body = resp.json()
        except httpx.HTTPError as e:
            raise MinerUError(f"HTTP {resp.status_code}: {e}", batch_id=batch_id) from None
        except ValueError:
            raise MinerUError("响应不是有效 JSON", batch_id=batch_id) from None
        if body.get("code") != 0:
            raise MinerUError(str(body.get("msg") or "MinerU 返回错误"),
                              code=body.get("code"), trace_id=body.get("trace_id"),
                              batch_id=batch_id)
        return body.get("data") or {}

    async def submit(self, file_path: Path, filename: str, options: ParseOptions) -> str:
        """申请上传链接 + PUT 文件字节（原子完成），返回 batch_id。

        PUT 失败时 MinerUError 携带 batch_id（申请已成功，编排层落库）。
        """
        payload = {"files": [{"name": filename}], **options}
        async with self._client_or_new(_TIMEOUT_UPLOAD) as client:
            resp = await client.post(f"{self._settings.mineru_base_url}/file-urls/batch",
                                     headers=self._headers(), json=payload)
            data = self._unwrap(resp)
            batch_id = data["batch_id"]
            upload_url = data["file_urls"][0]

            put = await client.put(upload_url, content=file_path.read_bytes())
            if put.status_code // 100 != 2:
                raise MinerUError(f"文件上传失败: HTTP {put.status_code}", batch_id=batch_id)
        return batch_id

    async def poll(self, provider_task_id: str) -> ParsePollResult:
        async with self._client_or_new(_TIMEOUT_API) as client:
            resp = await client.get(
                f"{self._settings.mineru_base_url}/extract-results/batch/{provider_task_id}",
                headers=self._headers())
            data = self._unwrap(resp, batch_id=provider_task_id)
        item = data["extract_result"][0]     # 单文件单 batch（§5.3 被否项②）
        raw_state = item["state"]
        if raw_state not in _STATE_MAP:
            raise MinerUError(f"未知 MinerU state: {raw_state}", batch_id=provider_task_id)
        progress = None
        if item.get("extract_progress"):
            progress = ParseProgress(extracted_pages=item["extract_progress"]["extracted_pages"],
                                     total_pages=item["extract_progress"]["total_pages"])
        return ParsePollResult(
            state=_STATE_MAP[raw_state], progress=progress,
            zip_url=item.get("full_zip_url"),
            error_code=item.get("err_code"), error_message=item.get("err_msg"),
            detail_state=raw_state,
        )

    async def download(self, zip_url: str, dest_dir: Path) -> None:
        """下载结果 zip 到临时文件（200MB 不入内存）并解包校验（§10.5）。"""
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest_dir / "result.zip.tmp"
        try:
            async with self._client_or_new(_TIMEOUT_DOWNLOAD) as client:
                async with client.stream("GET", zip_url) as resp:
                    if resp.status_code // 100 != 2:
                        raise MinerUError(f"结果包下载失败: HTTP {resp.status_code}")
                    with tmp.open("wb") as out:
                        async for chunk in resp.aiter_bytes():
                            out.write(chunk)
            extract_parsed_zip(tmp, dest_dir)
        finally:
            tmp.unlink(missing_ok=True)

    def _client_or_new(self, timeout: httpx.Timeout):
        """返回已注入的测试 client（调用方负责生命周期）或新建上下文管理器。"""
        if self._client is not None:
            return _PresetClient(self._client)
        return httpx.AsyncClient(timeout=timeout)


class _PresetClient:
    """包装注入的 client 为 async context manager（不关闭外部资源）。"""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._client

    async def __aexit__(self, *exc) -> None:
        return None
