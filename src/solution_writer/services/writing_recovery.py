"""写作侧重启恢复（docs/m2-design.md §5.5）。

不自动重跑（写作无外部可恢复任务标识，重跑产生费用与不确定内容）；
非终态置 failed(interrupted)，章节部分正文保留 + truncated=1。
lifespan 内先于 M1 解析对账调用（§5.5「先写作后解析」）。
"""

from solution_writer.app_context import AppContext
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.runs import RunsRepo

__all__ = ["reconcile_writing_on_startup"]


def reconcile_writing_on_startup(ctx: AppContext) -> None:
    """同步状态迁移：running runs → failed(interrupted)；writing 章 → failed(interrupted)+truncated。"""
    runs = RunsRepo(ctx.db)
    for run in runs.list_running():
        runs.mark_finished(run["id"], "failed",
                           error_code="interrupted", error_message="服务重启中断")
    chapters = ChaptersRepo(ctx.db)
    for ch in chapters.list_by_status_all("writing"):
        chapters.update(ch["id"], status="failed",
                        error_code="interrupted", truncated=1)
