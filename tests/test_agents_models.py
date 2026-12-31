"""模型工厂测试（docs/m2-design.md §14；FakeModel 见 tests/fakes_model.py）。"""
from solution_writer.agents.models import build_model


def test_build_model_returns_model_with_purpose_config():
    # 生产工厂在无 key 时返回 DashScopeChatModel（不实际调用网络）
    from solution_writer.config import Settings
    model = build_model(Settings(mineru_api_token=""), "writing")
    assert model is not None


def test_fake_model_script_rounds():
    # FakeModel 按脚本弹 ChatResponse；耗尽重复末项
    import asyncio

    from agentscope.message import TextBlock
    from agentscope.model._model_response import ChatResponse

    from tests.fakes_model import FakeModel

    r1 = ChatResponse(content=[TextBlock(type="text", text='{"params": []}')], is_last=True)
    model = FakeModel(script=[r1])
    resp = asyncio.run(model([], tools=None))
    assert resp is r1
    resp2 = asyncio.run(model([], tools=None))
    assert resp2 is r1                                      # 耗尽重复末项


def test_fake_model_records_calls():
    import asyncio

    from agentscope.message import TextBlock
    from agentscope.model._model_response import ChatResponse

    from tests.fakes_model import FakeModel

    model = FakeModel(script=[ChatResponse(content=[TextBlock(type="text", text="ok")],
                                           is_last=True)])
    asyncio.run(model([{"role": "user"}], tools=[{"type": "function"}]))
    assert model.calls and model.calls[0]["tools"]
