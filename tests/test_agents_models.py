"""模型工厂测试（docs/m2-design.md §14；FakeModel 见 tests/fakes_model.py）。"""
from solution_writer.agents.models import build_model


def test_build_model_returns_model_with_purpose_config():
    # 审查修复 C1：parameters 必须是 Parameters 对象（生产调用路径做属性访问，
    # dict 会在首次真实调用时 AttributeError）；purpose → 温度/模型名映射（I6）
    from solution_writer.config import Settings
    settings = Settings(_env_file=None, dashscope_api_key="k")
    model = build_model(settings, "writing")
    assert model.parameters.temperature == settings.temperature_writing
    assert model.parameters.max_tokens == settings.chapter_max_tokens    # M2-5
    assert model.model == settings.model

    extract = build_model(settings, "extract")
    assert extract.parameters.temperature == settings.temperature_review   # 抽取 0.2
    outline = build_model(settings, "outline")
    assert outline.parameters.temperature == settings.temperature_outline
    summary = build_model(settings, "summary")
    assert summary.parameters.max_tokens == settings.summary_max_tokens    # M2-4
    assert summary.parameters.temperature == settings.temperature_review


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


def test_fake_model_stream_script():
    # M2-5：script 项可为 async generator（流式 chunks）；末块 is_last 带完整文本
    import asyncio
    import inspect

    from agentscope.model._model_response import ChatResponse, FinishedReason

    from tests.fakes_model import FakeModel, stream_script

    async def scenario():
        gen = stream_script(["你好", "世界"], finished_reason=FinishedReason.LENGTH)
        model = FakeModel(script=[gen])
        res = await model([], tools=None)
        assert inspect.isasyncgen(res)
        chunks = [c async for c in res]
        assert [c.is_last for c in chunks] == [False, False, True]
        assert chunks[-1].content[0].text == "你好世界"
        assert chunks[-1].finished_reason == FinishedReason.LENGTH
        assert all(isinstance(c, ChatResponse) for c in chunks)

    asyncio.run(scenario())
