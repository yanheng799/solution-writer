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
    ParseOptions,
    ParsePollResult,
    ParseProgress,
    ProviderState,
)

__all__ = ["MinerUError", "MinerUProvider", "ParseValidationError", "extract_parsed_zip"]


class ParseValidationError(Exception):
    """zip 校验失败（R1/R2；R3/R4 尽力项不失败，§10.5）。"""


class MinerUError(Exception):
    """MinerU API 错误（code≠0 / HTTP 异常 / PUT 失败）。

    属性：code（业务码或 HTTP 状态码）、trace_id、batch_id——申请链接成功后
    失败的场景携带，编排层置 failed 时落库（issue #5「申请链接成功即落库」）；
    category 为 §10.4 错误码（编排层直接用作 parse_error_code）；retryable=True
    的 submit_failed 由编排层重试（§10.4 场景①：1s/4s/16s 退避 3 次）。
    """

    def __init__(self, message: str, *, code: int | str | None = None,
                 trace_id: str | None = None, batch_id: str | None = None,
                 category: str = "internal_error", retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.trace_id = trace_id
        self.batch_id = batch_id
        self.category = category
        self.retryable = retryable


# ------------------------------------------------------------ 错误分类（§10.4）

#: 已核实的官方业务码（官方文档示例；完整码表官方未公开，实现期复核）
CODE_CATEGORY_MAP = {40100: "auth_failed"}

#: msg 关键词兜底（真实码表复核前的务实分类；顺序敏感——先具体后宽泛）
_KEYWORD_CATEGORIES = (("quota", "额度", "quota_exceeded"),
                       ("too large", "大小超限", "file_too_large"),
                       ("page", "页数", "page_limit_exceeded"),
                       ("token", "auth", "鉴权", "auth_failed"))

__all__ = ["CODE_CATEGORY_MAP", "MinerUError", "MinerUProvider",
           "ParseValidationError", "classify_message", "extract_parsed_zip"]


def classify_message(msg: str) -> str | None:
    """msg 关键词 → §10.4 错误码；无匹配返回 None。"""
    lowered = (msg or "").lower()
    for *keywords, category in _KEYWORD_CATEGORIES:
        if any(k.lower() in lowered for k in keywords):
            return category
    return None


def _classify_business_code(code: int | str | None, msg: str | None) -> tuple[str, bool]:
    """业务 code≠0 → (错误码, retryable)。未知码按 param_error（实现缺陷倾向）。"""
    if code in CODE_CATEGORY_MAP:
        return CODE_CATEGORY_MAP[code], False
    by_msg = classify_message(msg or "")
    if by_msg:
        return by_msg, False
    return "param_error", False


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
        """业务包裹解包：code≠0 即错误（§10.2）；按 §10.4 分类。"""
        category, retryable = "param_error", False
        status = resp.status_code
        if status in (401, 403):
            category, retryable = "auth_failed", False
        elif status == 429 or status >= 500:
            category, retryable = "submit_failed", True     # 网络类 → 编排层退避重试
        try:
            resp.raise_for_status()
            body = resp.json()
        except httpx.HTTPError as e:
            raise MinerUError(f"HTTP {status}: {e}", batch_id=batch_id,
                              category=category, retryable=retryable) from None
        except ValueError:
            raise MinerUError("响应不是有效 JSON", batch_id=batch_id,
                              category=category, retryable=retryable) from None
        if body.get("code") != 0:
            code_cat, code_retry = _classify_business_code(body.get("code"),
                                                           str(body.get("msg") or ""))
            raise MinerUError(str(body.get("msg") or "MinerU 返回错误"),
                              code=body.get("code"), trace_id=body.get("trace_id"),
                              batch_id=batch_id, category=code_cat, retryable=code_retry)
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

            # PUT 是 §10.4 场景① 的一部分（申请链接/PUT/提交后立即 failed）：
            # 网络异常与 429/5xx 可重试（编排层退避）；401/403 鉴权；其余 4xx 参数
            try:
                put = await client.put(upload_url, content=file_path.read_bytes())
            except httpx.HTTPError as e:
                raise MinerUError(f"文件上传失败: {e}", batch_id=batch_id,
                                  category="submit_failed", retryable=True) from None
            if put.status_code // 100 != 2:
                status = put.status_code
                if status in (401, 403):
                    cat, retry = "auth_failed", False
                elif status == 429 or status >= 500:
                    cat, retry = "submit_failed", True
                else:
                    cat, retry = "param_error", False
                raise MinerUError(f"文件上传失败: HTTP {status}", batch_id=batch_id,
                                  category=cat, retryable=retry)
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
            async with self._client_or_new(_TIMEOUT_DOWNLOAD) as client, \
                    client.stream("GET", zip_url) as resp:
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
