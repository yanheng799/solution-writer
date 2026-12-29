"""MinerU zip 校验与 Provider 测试（docs/m1-design.md §10.2/§10.5）。

Provider 测试经 httpx.MockTransport 模拟 API，CI 无网络。
"""
import asyncio
import json

import httpx
import pytest

from solution_writer.config import Settings
from solution_writer.parser.base import ParseOptions, ProviderState
from solution_writer.parser.mineru import (
    MinerUError,
    MinerUProvider,
    ParseValidationError,
    extract_parsed_zip,
)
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


# ------------------------------------------------------- MinerUProvider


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
        if request.url.path.endswith("/file-urls/batch"):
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
        if request.url.path.endswith("/file-urls/batch"):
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


# ------------------------------------------- 错误分类（M1-6，§10.4）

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


# ------------------------------------------- PUT 阶段分类（审查修复 Important-1，§10.4 场景①）

def test_put_http_500_is_retryable_submit_failed(tmp_path):
    # PUT 是 §10.4 场景① 的一部分：5xx → submit_failed retryable（编排层重试）
    def handler(request):
        if request.url.path.endswith("/file-urls/batch"):
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "b-put", "file_urls": ["http://test/put"]}})
        return httpx.Response(500)

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "submit_failed" and ei.value.retryable is True
    assert ei.value.batch_id == "b-put"                      # 申请已成功，落库凭据


def test_put_http_401_is_auth_failed(tmp_path):
    def handler(request):
        if request.url.path.endswith("/file-urls/batch"):
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "b-put", "file_urls": ["http://test/put"]}})
        return httpx.Response(401)

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "auth_failed" and ei.value.retryable is False


def test_put_network_error_is_retryable(tmp_path):
    # PUT 网络异常（连接重置等）→ submit_failed retryable
    def handler(request):
        if request.url.path.endswith("/file-urls/batch"):
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "b-put", "file_urls": ["http://test/put"]}})
        raise httpx.ConnectError("connection reset")

    provider = _provider(tmp_path, handler)
    with pytest.raises(MinerUError) as ei:
        asyncio.run(_submit(provider, tmp_path))
    assert ei.value.category == "submit_failed" and ei.value.retryable is True
