"""解析状态机——迁移的唯一代码权威（docs/m1-design.md §10.3）。

迁移表逐字（单向，除 reparse 外不可逆）：
    pending   --上传链接申请+PUT 完成-->  uploaded
    uploaded  --轮询 uploading/pending--> submitted
    submitted --running/converting----> parsing
    parsing   --done+zip 校验通过------> completed
    *         --任一步失败-------------> failed
    failed    --reparse---------------> pending

每个迁移函数集中「目标状态 + 该迁移涉及的字段清单」——调用方（ingest 编排、
reparse 路由）不得自行 repo.update(parse_status=...)。轮询驱动的中间态迁移
经 next_poll_status 计算；前置状态以 docstring 声明，不做运行时守卫（避免
行为变更；M2 状态机如需守卫再引入）。
"""

from solution_writer.db import utc_now
from solution_writer.parser.base import ParsePollResult, ProviderState
from solution_writer.repositories.files import FileRepo

__all__ = ["mark_poll_status", "mark_started", "mark_uploaded", "next_poll_status",
           "record_failure", "reset_for_reparse", "set_terminal_complete"]

#: QUEUED 时按 MinerU 原始 state 的本地迁移行（§10.3 映射；waiting-file = 本地
#: 已 uploaded，幂等确认不迁移）
_QUEUED_TRANSITIONS = {"uploading": "submitted", "pending": "submitted"}


def next_poll_status(current: str, result: ParsePollResult) -> str | None:
    """迁移表纯函数：返回应迁入的状态，None = 不迁移。

    - RUNNING → parsing（已 parsing 则 None）
    - QUEUED + uploading/pending → submitted（仅从 uploaded）
    - QUEUED + waiting-file → None（本地已 uploaded，幂等确认）
    """
    if result.state is ProviderState.RUNNING:
        return "parsing" if current != "parsing" else None
    if result.state is ProviderState.QUEUED and result.detail_state in _QUEUED_TRANSITIONS:
        return "submitted" if current == "uploaded" else None
    return None


def mark_started(repo: FileRepo, file_id: str) -> None:
    """解析开始（pending 仍 pending，仅时间戳）。"""
    repo.update(file_id, parse_started_at=utc_now())


def mark_uploaded(repo: FileRepo, file_id: str, batch_id: str) -> None:
    """pending → uploaded（§10.3 唯一时点规则：uploaded = PUT 完成）。
    前置：submit 已成功返回 batch_id。"""
    repo.update(file_id, mineru_batch_id=batch_id, parse_status="uploaded")


def mark_poll_status(repo: FileRepo, file_id: str, new_status: str) -> None:
    """轮询驱动的中间态迁移（uploaded → submitted → parsing，§10.3 映射行）。"""
    repo.update(file_id, parse_status=new_status)


def set_terminal_complete(repo: FileRepo, file_id: str, parsed_dir_markdown: str,
                          middle_json_path: str | None) -> None:
    """parsing → completed（前置：zip 校验通过、切块入库完成）。
    degraded = middle_json_path 为 None。"""
    repo.update(file_id, parse_status="completed",
                markdown_path=parsed_dir_markdown,
                middle_json_path=middle_json_path,
                parse_finished_at=utc_now())


def record_failure(repo: FileRepo, file_id: str, code: str, message: str,
                   batch_id: str | None = None) -> None:
    """任意状态 → failed（§10.4：错误码 + err_msg/trace_id 透传）。
    batch_id：申请链接成功后失败的场景携带落库（issue #5）。"""
    fields = {"parse_status": "failed", "parse_error_code": code,
              "parse_error_message": message, "parse_finished_at": utc_now()}
    if batch_id:
        fields["mineru_batch_id"] = batch_id
    repo.update(file_id, **fields)


def reset_for_reparse(repo: FileRepo, file_id: str) -> None:
    """failed → pending（§5.3 reparse）：重置状态与产物字段，重走全流程。
    新 batch_id 在 submit 成功后由 mark_uploaded 覆写。"""
    repo.update(file_id, parse_status="pending", parse_error_code=None,
                parse_error_message=None, markdown_path=None,
                middle_json_path=None, full_zip_url=None)
