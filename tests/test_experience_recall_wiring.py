"""切片 6 召回接线测试（docs/m2-design.md §11.2/§11.5/§10.2/§12.4）：
写作提示词注入 preference+structure、评审输入注入 review、大纲上下文注入 structure。
"""
import asyncio

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse

from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.context import assemble_writing_context
from solution_writer.services.outline import build_outline_context
from solution_writer.services.writing import (
    accept_chapter_generate,
    run_chapter_generate,
)
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _seed(ctx, pid):
    repo = ExperiencesRepo(ctx.db)
    repo.insert(scope="project", category="preference", content="表格须显式标注单位",
                source="edit", project_id=pid)
    repo.insert(scope="project", category="structure", content="小节须有结论段",
                source="edit", project_id=pid)
    repo.insert(scope="project", category="review", content="评审须核对标注单位",
                source="review", project_id=pid)


def test_assemble_recalls_writing_experiences(make_app):
    app = make_app()
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    _seed(ctx, pid)
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "总体设计", "level": 1,
         "outline_note": "标注单位、结论段"}])[0]
    chapter = ChaptersRepo(ctx.db).get(cid)
    blocks = asyncio.run(assemble_writing_context(ctx, pid, chapter))
    assert "表格须显式标注单位" in blocks["experience_block"]
    assert "小节须有结论段" in blocks["experience_block"]
    assert "评审须核对标注单位" not in blocks["experience_block"]  # 写作不注入 review


def test_pipeline_injects_writing_and_review_experiences(make_app):
    fake = FakeModel(script=[_resp("# 总体设计\n正文"), _resp('{"issues":[]}'),
                             _resp("结论：摘要。")])
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "writing")
    _seed(ctx, pid)
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "总体设计", "level": 1,
         "outline_note": "标注单位、结论段"}])[0]

    async def scenario():
        accepted = accept_chapter_generate(ctx.db, pid, cid)
        await run_chapter_generate(ctx, pid, cid, accepted["run"]["id"])

    asyncio.run(scenario())
    writing_prompt = str(fake.calls[0]["messages"])
    review_input = str(fake.calls[1]["messages"])
    assert "表格须显式标注单位" in writing_prompt
    assert "评审须核对标注单位" in review_input
    assert "表格须显式标注单位" not in review_input     # 评审只注入 review 类


def test_outline_context_recalls_structure_experiences(make_app):
    app = make_app()
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("智慧园区项目")["id"]
    _seed(ctx, pid)
    context = build_outline_context(ctx, pid)
    assert "小节须有结论段" in context                  # structure 注入
    assert "表格须显式标注单位" not in context          # preference 不进大纲
    assert "（暂无）" not in context.split("结构类经验")[1].split("要求")[0]


def test_recall_empty_keeps_placeholder(make_app):
    app = make_app()
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "总体设计", "level": 1}])[0]
    blocks = asyncio.run(assemble_writing_context(
        ctx, pid, ChaptersRepo(ctx.db).get(cid)))
    assert blocks["experience_block"] == ""
    assert "结构类经验：（暂无）" in build_outline_context(ctx, pid)