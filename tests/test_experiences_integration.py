"""切片 6 集成：编辑确认 → 提炼入库 → 后续章节写作/评审可检索到经验
（roadmap M2 验收「修改被记录并提炼为经验，后续章节可检索」；§12/§11.2/§11.5）。
"""
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.projects import ProjectRepo
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def test_edit_distill_then_next_chapter_recalls(make_app):
    fake = FakeModel(script=[
        # 章1：写作 → 评审通过 → 摘要
        _resp("# 章1\nv1"), _resp('{"issues":[]}'), _resp("结论：章1摘要。"),
        # 章1 编辑确认：摘要重算 → 提炼（edit → preference）
        _resp("结论：章1新摘要。"),
        _resp(json.dumps({"experiences": [
            {"category": "preference", "content": "表格须显式标注单位"}]},
            ensure_ascii=False)),
        # 章2：写作（提示词应含提炼经验）→ 评审（应含评审经验）→ 摘要
        _resp("# 章2\n正文"), _resp('{"issues":[]}'), _resp("结论：章2摘要。"),
    ])
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "outline_pending")
    client = TestClient(app)

    # 既有评审经验（模拟历史积累）：内容含章2要点查询词「标注单位」
    ExperiencesRepo(ctx.db).insert(scope="project", category="review",
                                   content="评审须核对标注单位", source="review",
                                   project_id=pid)
    assert client.put(f"/api/projects/{pid}/outline",
                      json={"content_md": "# 章1\n要点一\n# 章2\n标注单位、数值核对"}
                      ).status_code == 200
    assert client.post(f"/api/projects/{pid}/outline/confirm").status_code == 200
    ids = [c["id"] for c in ChaptersRepo(ctx.db).list_by_project(pid)]

    # 章1 生成 → 编辑确认（触发 edit 提炼）
    assert client.post(f"/api/projects/{pid}/chapters/{ids[0]}/generate"
                       ).status_code == 202
    q = subscribe(ctx, pid)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm",
                    json={"content_md": "# 章1\n编辑后正文"})
    assert r.status_code == 200 and r.json()["experience_run_id"] is not None
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert any(e == "experience.distilled" for e, _ in events)
    rows = ExperiencesRepo(ctx.db).list_by_project(pid)
    assert any(r["content"] == "表格须显式标注单位" and r["source"] == "edit"
               for r in rows)

    # 章2 生成 → 写作提示词含提炼经验、评审输入含评审经验
    assert client.post(f"/api/projects/{pid}/chapters/{ids[1]}/generate"
                       ).status_code == 202
    writing_prompt = str(fake.calls[5]["messages"])
    review_input = str(fake.calls[6]["messages"])
    assert "表格须显式标注单位" in writing_prompt
    assert "评审须核对标注单位" in review_input
    assert "表格须显式标注单位" not in review_input

    # 章2 确认（无编辑无 issues → 不提炼）→ completed
    r = client.post(f"/api/projects/{pid}/chapters/{ids[1]}/confirm")
    assert r.status_code == 200 and r.json()["experience_run_id"] is None
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    assert len(fake.calls) == 8