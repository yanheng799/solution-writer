"""模型工厂（docs/m2-design.md §14）——按 purpose 取模型名与温度。

purpose ∈ {writing, review, summary, outline, extract, distill}；
温度映射（§13 头部/§15）：writing→TEMPERATURE_WRITING，其余→TEMPERATURE_REVIEW，
outline→TEMPERATURE_OUTLINE。测试注入 FakeModel（tests/fakes_model.py）。
"""

from agentscope.credential import DashScopeCredential
from agentscope.model import DashScopeChatModel

from solution_writer.config import Settings

__all__ = ["build_model"]

_PURPOSE_TEMPERATURE = {
    "writing": "temperature_writing",
    "outline": "temperature_outline",
}


def build_model(settings: Settings, purpose: str) -> DashScopeChatModel:
    """按 purpose 构造 DashScope 模型（不校验 key——端点层 503 判定）。"""
    temperature = getattr(settings, _PURPOSE_TEMPERATURE.get(purpose, "temperature_review"))
    model_name = (settings.model_strong if purpose == "review"
                  else settings.model)
    parameters = DashScopeChatModel.Parameters(temperature=temperature)
    if purpose == "writing":                 # 单次写作输出上限（§15，续写触发源）
        parameters = DashScopeChatModel.Parameters(
            temperature=temperature, max_tokens=settings.chapter_max_tokens)
    if purpose == "summary":                 # 摘要/压缩轻量调用限输出（§11.3）
        parameters = DashScopeChatModel.Parameters(
            temperature=temperature, max_tokens=settings.summary_max_tokens)
    return DashScopeChatModel(
        # key 缺失时用占位值让构造通过——端点层在 create run 之前 503 拦截（§15）
        credential=DashScopeCredential(api_key=settings.dashscope_api_key or "unset"),
        model=model_name,
        stream=purpose == "writing",
        parameters=parameters,
    )
