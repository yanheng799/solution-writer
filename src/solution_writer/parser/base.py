"""ParserProvider 抽象与数据类（docs/m1-design.md §10.6，D10 本地部署切换预留）。

上层编排只见本模块的类型；MinerU 概念（batch_id/task_id）封装在
parser/mineru.py 实现内部（T-5）。补充：
- ParsePollResult.detail_state——§10.3 迁移表要求区分 waiting-file（本地已
  uploaded，幂等）与 uploading/pending（→submitted），四值 ProviderState 无法
  表达；detail_state 为 Provider 原始 state 串（实现自定义词表）。
- ProviderError/ParseValidationError——错误契约（§10.4 category/retryable），
  实现侧异常必须继承二者之一，编排层据此分发错误码。
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol, TypedDict

__all__ = [
    "ParseOptions", "ParsePollResult", "ParseProgress", "ParseValidationError",
    "ParserProvider", "ProviderError", "ProviderState", "category_from_http_status",
]


class ProviderError(Exception):
    """Provider 调用失败（HTTP 异常 / 业务 code / PUT 失败）——§10.4 错误契约。

    属性：
    - category：§10.4 错误码（编排层直接用作 parse_error_code）；
    - retryable：True 时提交阶段由编排层退避重试（1s/4s/16s）；
    - code/trace_id：业务码与链路追踪 id（透传入 parse_error_message）；
    - batch_id：申请链接成功后失败的场景携带，编排层置 failed 时落库（issue #5）。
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


class ParseValidationError(Exception):
    """解析结果校验失败（R1/R2 必需项，§10.5；编排层归 incomplete）。"""


def category_from_http_status(status: int) -> tuple[str, bool]:
    """HTTP 状态码 → (§10.4 错误码, retryable)——各 Provider 共用的传输层分类。

    401/403 → auth_failed；429/5xx → submit_failed（可重试）；其余 4xx →
    param_error。业务 code 分类由实现自定义（如 MinerU 的 CODE_CATEGORY_MAP）。
    """
    if status in (401, 403):
        return "auth_failed", False
    if status == 429 or status >= 500:
        return "submit_failed", True
    return "param_error", False


class ParseOptions(TypedDict, total=False):
    model_version: str
    language: str
    enable_formula: bool
    enable_table: bool


class ProviderState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParseProgress:
    extracted_pages: int
    total_pages: int


@dataclass
class ParsePollResult:
    state: ProviderState
    progress: ParseProgress | None      # RUNNING 时可能提供
    zip_url: str | None                 # DONE 时必填
    error_code: int | str | None        # FAILED 时必填（MinerU err_code 原样）
    error_message: str | None           # FAILED 时必填（MinerU err_msg）
    detail_state: str                   # Provider 原始 state 串（§10.3 精细映射用）


class ParserProvider(Protocol):
    async def submit(self, file_path: Path, filename: str, options: ParseOptions) -> str:
        """提交解析，返回 provider 任务标识。"""
        ...

    async def poll(self, provider_task_id: str) -> ParsePollResult:
        """查询一次解析状态。"""
        ...

    async def download(self, zip_url: str, dest_dir: Path) -> None:
        """下载结果 zip 并解包校验（R1/R2，§10.5）到 dest_dir。"""
        ...


__all__ = [
    "ParseOptions", "ParsePollResult", "ParseProgress",
    "ParserProvider", "ProviderState",
]
