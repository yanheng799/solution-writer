"""切片 7 集成：completed 后改参数 → stale 联动 → document 409 →
recheck-all 解除 → document 200；另一路径 stale → generate 重写清 reasons
（roadmap M2 验收「参数修改联动章节失效与复核」；§9.5/§6.3）。
"""
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def test_param_change_stale_then_recheck_all_then_document(make_app):
    fake = FakeModel(script=[
        # 章1：写作 → 评审通过 → 摘要
        _resp("# 章1\n本方案工期为 90 天。"), _resp('{"issues":[]}'),
        _resp("结论：章1摘要。"),
    ])
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "outline_pending")
    client = TestClient(app)
    assert client.put(f"/api/projects/{pid}/outline",
                      json={"content_md": "# 章1\n工期要点"}).status_code == 200
    assert client.post(f"/api/projects/{pid}/outline/confirm").status_code == 200
    cid = ChaptersRepo(ctx.db).list_by_project(pid)[0]["id"]
    assert client.post(f"/api/projects/{pid}/chapters/{cid}/generate"
                       ).status_code == 202
    assert client.post(f"/api/projects/{pid}/chapters/{cid}/confirm"
                       ).status_code == 200
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    item = ParamsRepo(ctx.db).create_user_item(pid, canonical_name="工期",
                                               value="90", unit="天")
    ParamsRepo(ctx.db).update_item(item["id"], status="confirmed")

    # 改参数值 → 章1 stale、completed 不回退、document 409
    q = subscribe(ctx, pid)
    r = client.patch(f"/api/projects/{pid}/params/{item['id']}",
                     json={"value": "120"})
    assert r.status_code == 200
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    assert ("chapter.stale", {"chapter_id": cid, "reasons": [
        {"param_id": item["id"], "name": "工期",
         "old_value": "90", "new_value": "120"}]}) in events
    assert ChaptersRepo(ctx.db).get(cid)["status"] == "stale"
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    r = client.get(f"/api/projects/{pid}/document")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "chapters_not_confirmed"

    # recheck-all → confirmed + reasons 清空 → document 200
    r = client.post(f"/api/projects/{pid}/chapters/recheck-all",
                    json={"confirm": True})
    assert r.status_code == 200 and r.json() == {"rechecked": 1}
    row = ChaptersRepo(ctx.db).get(cid)
    assert row["status"] == "confirmed"
    assert json.loads(row["stale_reasons_json"]) == []
    r = client.get(f"/api/projects/{pid}/document")
    assert r.status_code == 200
    assert r.text == "# 章1\n本方案工期为 90 天。"


def test_stale_chapter_regenerate_clears_reasons(make_app):
    fake = FakeModel(script=[
        _resp("# 章1\n旧稿工期 90 天"), _resp('{"issues":[]}'), _resp("结论：旧摘要"),
        # stale 后重写：写作 → 评审 → 摘要
        _resp("# 章1\n新稿工期 120 天"), _resp('{"issues":[]}'), _resp("结论：新摘要"),
    ])
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "writing")
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章1", "level": 1}])[0]
    client = TestClient(app)
    assert client.post(f"/api/projects/{pid}/chapters/{cid}/generate"
                       ).status_code == 202
    assert client.post(f"/api/projects/{pid}/chapters/{cid}/confirm"
                       ).status_code == 200
    item = ParamsRepo(ctx.db).create_user_item(pid, canonical_name="工期",
                                               value="90", unit="天")
    ParamsRepo(ctx.db).update_item(item["id"], status="confirmed")
    assert client.patch(f"/api/projects/{pid}/params/{item['id']}",
                        json={"value": "120"}).status_code == 200
    assert ChaptersRepo(ctx.db).get(cid)["status"] == "stale"

    # stale 章可 generate（completed→writing 回退由受理处理）；成功后 reasons 清空
    assert client.post(f"/api/projects/{pid}/chapters/{cid}/generate",
                       json={"rewrite_instruction": "工期改为 120 天"}
                       ).status_code == 202
    row = ChaptersRepo(ctx.db).get(cid)
    assert row["status"] == "awaiting_confirm"
    assert json.loads(row["stale_reasons_json"]) == []
    assert "120" in row["content_md"]