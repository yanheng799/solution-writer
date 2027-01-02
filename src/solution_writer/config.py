"""应用配置（docs/m1-design.md §12）。

密钥类变量不带 SOLUTION_WRITER_ 前缀（对齐官方 SDK 约定）；其余带前缀。
支持 .env（gitignored）。
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOLUTION_WRITER_", env_file=".env", extra="ignore"
    )

    data_dir: Path = Path("./data")
    max_upload_bytes: int = 200 * 1024 * 1024  # MinerU 硬限 200MB（§10.2）
    mineru_base_url: str = "https://mineru.net/api/v4"
    max_poll_seconds: int = 1800
    poll_base_interval: float = 3.0  # 轮询起始间隔秒，×1.5 封顶 15s（§10.3）
    heartbeat_seconds: float = 15.0  # SSE 心跳间隔（§6.2）
    submit_retry_base_seconds: float = 1.0  # 提交重试退避基值，×4^n → 1s/4s/16s（§10.4）
    # M2（docs/m2-design.md §15）
    model: str = 'qwen-plus'
    model_strong: str = 'qwen-max'
    param_retrieval: str = 'ranked'          # ranked / agentic / both（D28）
    param_candidate_limit: int = 60          # 非冲突候选上限（A2）
    temperature_writing: float = 0.6
    temperature_review: float = 0.2          # 评审/摘要/经验/抽取/压缩共用
    temperature_outline: float = 0.4         # 大纲生成（§19-1 暂定）
    context_summary_budget: int = 3600       # 前序摘要预算（字符，§11.4）
    summary_max_tokens: int = 512            # 摘要/压缩输出上限（§11.3）
    chapter_target_chars: int | None = None  # 空=模板各章中位数，无模板回退 2000（§13.3）
    chapter_max_tokens: int = 4096           # 单次写作输出上限（影响续写触发，§15）
    max_rewrites: int = 2                    # 自动重写次数上限（§11.5）
    max_continuations: int = 2               # 自动续写次数上限（§11.6）
    fts_tokenizer: str = "trigram"
    # M4（章节 skill）：模板库名与工法覆盖目录名；模板名为空 → 不注入 skill
    skills_template: str = ""
    skills_procedure: str = ""
    mineru_api_token: str = Field(default="", validation_alias="MINERU_API_TOKEN")
    dashscope_api_key: str = Field(default="", validation_alias="DASHSCOPE_API_KEY")
