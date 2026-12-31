"""领域词表——跨层共享的枚举与状态分类（单一事实源）。

历史上的分散定义（category 三处、非终态两组同名不同成员、上传白名单在
路由层）收敛于此；消费方：api/services/scripts。
"""

from enum import StrEnum

__all__ = [
    "ALLOWED_SUFFIXES",
    "BUSY_STATUSES",
    "CATEGORIES",
    "RESUMABLE_STATUSES",
    "RETRYABLE_PARSE_CODES",
    "TERMINAL_STATUSES",
    "Category",
    "CategoryCN",
]


class Category(StrEnum):
    """资料类别（D24/D25：项目资料 / 模板 / 优秀样例）。"""

    PROJECT_MATERIAL = "project_material"
    TEMPLATE = "template"
    EXEMPLAR = "exemplar"


CATEGORIES = {c.value for c in Category}

#: 展示用中文名（§8.3 citation 展示串）
CategoryCN = {Category.PROJECT_MATERIAL: "项目资料", Category.TEMPLATE: "模板",
              Category.EXEMPLAR: "优秀样例"}

#: 上传后缀白名单（§5.3；MinerU 支持范围）
ALLOWED_SUFFIXES = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".jpg", ".jpeg", ".png"}

#: busy 判定（§5.3）：项目/文件删除的 409 file_busy/project_busy 依据——
#: 含 pending（等锁/排队中也算占用）
BUSY_STATUSES = ("pending", "uploaded", "submitted", "parsing")

#: 对账恢复分支（§10.3）：PUT 已确认完成、必然已有 batch_id 的状态
RESUMABLE_STATUSES = ("uploaded", "submitted", "parsing")

#: 终态（迁移表：单向，除 reparse 外不可逆）
TERMINAL_STATUSES = ("completed", "failed")

#: SSE file.parse.failed 的 retryable 判定（§10.4 + §10.1：parse_unavailable
#: 配置 token 后 reparse 即可，语义可重试）
RETRYABLE_PARSE_CODES = frozenset({"submit_failed", "incomplete", "poll_timeout",
                                   "internal_error", "parse_unavailable"})
