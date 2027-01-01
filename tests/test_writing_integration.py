"""写作全链路集成（docs/m2-design.md §16：参数确认 → 大纲确认 → 逐章生成
（含 1 次重写）→ 确认 → completed；SSE 事件序列断言；FakeModel 零网络）。
"""

import asyncio
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.writing import (
    accept_chapter_generate,
    run_chapter_generate,
)
from tests.fakes_model import FakeModel
from tests.test_sse_endpoint import _collect


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


_ISSUE = {"severity": "high", "type": "param", "quote": "90", "suggestion": "改 120"}


def test_full_chain_params_outline_chapters_completed(make_app):
    fake = FakeModel(script=[
        # 章1：写作 v1 → 评审 1 issue → 重写 v2 → 评审通过 → 摘要
        _resp("# 章1\nv1"), _resp(json.dumps({"issues": [_ISSUE]})),
        _resp("# 章1\nv2"), _resp('{"issues":[]}'), _resp("结论：章1摘要。"),
        # 章2（经 API generate）：写作 → 评审通过 → 摘要
        _resp("# 章2\n正文"), _resp('{"issues":[]}'), _resp("结论：章2摘要。"),
    ])
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    client = TestClient(app)

    # 参数确认（种子候选 → 全采纳 → confirm）
    ParamsRepo(ctx.db).bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])
    ParamsRepo(ctx.db).accept_all_candidates(pid)
    ProjectRepo(ctx.db).set_stage(pid, "params_pending")
    assert client.post(f"/api/projects/{pid}/params/confirm", json={}).status_code == 200

    # 大纲编辑 + 确认 → 2 章，stage writing
    assert client.put(f"/api/projects/{pid}/outline",
                      json={"content_md": "# 章1\n要点一\n# 章2\n要点二"}).status_code == 200
    r = client.post(f"/api/projects/{pid}/outline/confirm")
    assert r.status_code == 200 and r.json()["created"] == 2
    assert ProjectRepo(ctx.db).get_stage(pid) == "writing"
    ids = [c["id"] for c in ChaptersRepo(ctx.db).list_by_project(pid)]

    # 章1：SSE 直驱（connected → started → delta → review0 → delta → review1 → awaiting）
    async def scenario():
        async def feed(c):
            accepted = accept_chapter_generate(c.db, pid, ids[0])
            await run_chapter_generate(c, pid, ids[0], accepted["run"]["id"])
        return await _collect(ctx, pid, feed=feed, stop_after=7)

    frames = asyncio.run(scenario())
    kinds = [f[0] for f in frames]
    assert kinds == ["connected", "chapter.started", "chapter.delta", "chapter.review",
                     "chapter.delta", "chapter.review", "chapter.awaiting_confirm"], kinds
    assert frames[0][1]["project"]["stage"] == "writing"
    assert frames[3][1] == {"chapter_id": ids[0], "round": 0, "issue_count": 1}
    assert frames[5][1]["round"] == 1 and frames[5][1]["issue_count"] == 0
    assert frames[6][1]["issues"] == [] and frames[6][1]["truncated"] is False
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["content_md"] == "# 章1\nv2" and row["status"] == "awaiting_confirm"
    assert row["summary"] == "结论：章1摘要。"

    # 章1 确认（采纳当前稿）→ 章2 经 API 生成 → 确认 → completed
    r = client.post(f"/api/projects/{pid}/chapters/{ids[0]}/confirm")
    assert r.status_code == 200 and r.json()["chapter"]["status"] == "confirmed"
    q = subscribe(ctx, pid)
    r = client.post(f"/api/projects/{pid}/chapters/{ids[1]}/generate")
    assert r.status_code == 202
    assert ChaptersRepo(ctx.db).get(ids[1])["status"] == "awaiting_confirm"
    r = client.post(f"/api/projects/{pid}/chapters/{ids[1]}/confirm")
    assert r.status_code == 200
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert ("project.stage", {"stage": "completed"}) in events
    assert len(fake.calls) == 8