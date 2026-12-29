"""ParserProvider 抽象与数据类（docs/m1-design.md §10.6，D10 本地部署切换预留）。

上层编排只见本模块的类型；MinerU 概念（batch_id/task_id）封装在
parser/mineru.py 实现内部（T-5）。唯一补充：ParsePollResult.detail_state——
§10.3 迁移表要求区分 waiting-file（本地已 uploaded，幂等）与
uploading/pending（→submitted），四值 ProviderState 无法表达。
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol, TypedDict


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
