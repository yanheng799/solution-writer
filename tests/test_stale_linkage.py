"""切片 7：参数变更 stale 联动（docs/m2-design.md §9.5；裁决 1-6）。

匹配纯函数 / PATCH 触发矩阵 / reason 追加与去重 / chapter.stale 事件 /
completed 不回退 / 生成成功清 reasons、失败保留。
"""
import json

import pytest
from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.db import init_db
from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.params import link_stale_chapters, stale_hit
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _drain(q):
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    return events


# ── 匹配纯函数（裁决 3）──────────────────────────────


def test_stale_hit_name_or_old_value():
    assert stale_hit("本方案工期为 90 天", "工期", "90")
    assert stale_hit("本方案周期为 90 天", "工期", "90")     # 仅旧值命中
    assert stale_hit("工期另行约定", "工期", "90")           # 仅名命中
    assert not stale_hit("无关正文", "工期", "90")


def test_stale_hit_ignores_whitespace_and_case():
    assert stale_hit("工期 9 0 天", "工期", "90")
    assert stale_hit("核心交换机 s12700e 部署", "S12700E", "x")
    assert not stale_hit("", "工期", "90")


def test_stale_hit_skips_empty_keys():
    assert not stale_hit("正文", "", "")


# ── 服务层：reason 追加与去重（裁决 4/5）─────────────


@pytest.fixture()
def db(tmp_path):
    return init_db(tmp_path / "data" / "stale.db")


def test_link_appends_reason_and_dedups_param_id(db):
    pid = ProjectRepo(db).create("P")["id"]
    ProjectRepo(db).set_stage(pid, "writing")
    item = ParamsRepo(db).create_user_item(pid, canonical_name="工期",
                                           value="90", unit="天")
    cid = ChaptersRepo(db).bulk_create(pid, [
        {"order_index": 1, "title": "章1", "level": 1}])[0]
    old_reason = {"param_id": item["id"], "name": "工期", "old_value": "60",
                  "new_value": "90", "detected_at": "t0"}
    ChaptersRepo(db).update(cid, content_md="工期 90 天", status="confirmed",
                            stale_reasons_json=json.dumps([old_reason]))
    after = dict(item, value="120")
    hits = link_stale_chapters(db, pid, item, after)
    assert [h["chapter_id"] for h in hits] == [cid]
    row = ChaptersRepo(db).get(cid)
    assert row["status"] == "stale"
    reasons = json.loads(row["stale_reasons_json"])
    assert len(reasons) == 1 and reasons[0] == old_reason   # 同 param_id 不追加


def test_link_only_confirmed_chapters(db):
    pid = ProjectRepo(db).create("P")["id"]
    ProjectRepo(db).set_stage(pid, "writing")
    item = ParamsRepo(db).create_user_item(pid, canonical_name="工期",
                                           value="90", unit="天")
    ids = ChaptersRepo(db).bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1} for i in (1, 2, 3)])
    ChaptersRepo(db).update(ids[0], content_md="工期 90", status="confirmed")
    ChaptersRepo(db).update(ids[1], content_md="工期 90", status="stale")
    ChaptersRepo(db).update(ids[2], content_md="工期 90", status="awaiting_confirm")
    hits = link_stale_chapters(db, pid, item, dict(item, value="120"))
    assert [h["chapter_id"] for h in hits] == [ids[0]]
    assert ChaptersRepo(db).get(ids[1])["status"] == "stale"
    assert ChaptersRepo(db).get(ids[2])["status"] == "awaiting_confirm"


# ── PATCH 触发矩阵（裁决 1/2/5）──────────────────────


def _setup(make_app, stage="writing", item_status="confirmed"):
    app = make_app(model_factory=lambda purpose: FakeModel(script=[]),
                   dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章1", "level": 1},
        {"order_index": 2, "title": "章2", "level": 1}])
    ChaptersRepo(ctx.db).update(ids[0], content_md="本方案工期为 90 天",
                                status="confirmed")
    ChaptersRepo(ctx.db).update(ids[1], content_md="无关正文", status="confirmed")
    item = ParamsRepo(ctx.db).create_user_item(pid, canonical_name="工期",
                                               value="90", unit="天")
    if item_status != "modified":
        item = ParamsRepo(ctx.db).update_item(item["id"], status=item_status)
    return app, ctx, pid, ids, item


def test_patch_value_marks_matching_chapter_stale(make_app):
    app, ctx, pid, ids, item = _setup(make_app)
    q = subscribe(ctx, pid)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 200 and r.json()["status"] == "modified"
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "stale"
    reasons = json.loads(row["stale_reasons_json"])
    assert reasons[0]["param_id"] == item["id"]
    assert reasons[0]["name"] == "工期"
    assert reasons[0]["old_value"] == "90" and reasons[0]["new_value"] == "120"
    assert reasons[0]["detected_at"]
    assert ChaptersRepo(ctx.db).get(ids[1])["status"] == "confirmed"
    events = _drain(q)
    unsubscribe(ctx, pid, q)
    stale = [(e, p) for e, p in events if e == "chapter.stale"]
    assert stale == [("chapter.stale", {
        "chapter_id": ids[0],
        "reasons": [{"param_id": item["id"], "name": "工期",
                     "old_value": "90", "new_value": "120"}]})]
    assert any(e == "params.updated" for e, _ in events)


def test_patch_modified_pre_status_triggers(make_app):
    app, ctx, pid, ids, item = _setup(make_app, item_status="modified")
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "stale"


def test_patch_unit_or_name_change_triggers(make_app):
    app, ctx, pid, ids, item = _setup(make_app)
    client = TestClient(app)
    r = client.patch(f"/api/projects/{pid}/params/{item['id']}",
                     json={"unit": "日历天"})
    assert r.status_code == 200
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "stale"
    reason = json.loads(row["stale_reasons_json"])[0]
    assert reason["old_value"] == reason["new_value"] == "90"


def test_patch_note_only_no_linkage(make_app):
    app, ctx, pid, ids, item = _setup(make_app)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"note": "备注"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"


def test_patch_status_only_no_linkage(make_app):
    app, ctx, pid, ids, item = _setup(make_app, item_status="modified")
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"status": "confirmed"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"


@pytest.mark.parametrize("status", ["rejected", "candidate"])
def test_patch_status_with_value_change_no_linkage(make_app, status):
    """审查修复：同次 PATCH 置 rejected/candidate 并改值 → 不联动（§9.5）。"""
    app, ctx, pid, ids, item = _setup(make_app)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"status": status, "value": "120"})
    assert r.status_code == 200 and r.json()["status"] == status
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "confirmed"
    assert json.loads(row["stale_reasons_json"]) == []


def test_patch_same_value_no_linkage(make_app):
    app, ctx, pid, ids, item = _setup(make_app)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "90"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"


def test_params_pending_no_linkage(make_app):
    app, ctx, pid, ids, item = _setup(make_app, stage="params_pending")
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"


@pytest.mark.parametrize("status", ["candidate", "rejected"])
def test_candidate_rejected_no_linkage(make_app, status):
    app, ctx, pid, ids, item = _setup(make_app, item_status=status)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"


def test_completed_stage_unchanged_on_stale(make_app):
    app, ctx, pid, ids, item = _setup(make_app, stage="completed")
    q = subscribe(ctx, pid)
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 200
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "stale"
    assert ProjectRepo(ctx.db).get_stage(pid) == "completed"
    events = _drain(q)
    unsubscribe(ctx, pid, q)
    assert not any(e == "project.stage" for e, _ in events)


def test_patch_unique_conflict_rolls_back(make_app):
    app, ctx, pid, ids, item = _setup(make_app)
    ParamsRepo(ctx.db).create_user_item(pid, canonical_name="工期",
                                        value="120", unit="天")
    r = TestClient(app).patch(f"/api/projects/{pid}/params/{item['id']}",
                              json={"value": "120"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "confirmed"
    assert ParamsRepo(ctx.db).get(item["id"])["value"] == "90"


# ── generate 解除（裁决 6）───────────────────────────


def _stale_chapter_setup(make_app, fake):
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok")
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, "writing")
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "章1", "level": 1}])[0]
    ChaptersRepo(ctx.db).update(
        cid, content_md="工期 90 天", status="stale",
        stale_reasons_json=json.dumps([{"param_id": "p1", "name": "工期",
                                        "old_value": "90", "new_value": "120",
                                        "detected_at": "t0"}]))
    return app, ctx, pid, cid


def test_generate_success_clears_stale_reasons(make_app):
    fake = FakeModel(script=[_resp("# 章1\n新正文"), _resp('{"issues":[]}'),
                             _resp("结论：摘要")])
    app, ctx, pid, cid = _stale_chapter_setup(make_app, fake)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{cid}/generate")
    assert r.status_code == 202
    row = ChaptersRepo(ctx.db).get(cid)
    assert row["status"] == "awaiting_confirm"
    assert json.loads(row["stale_reasons_json"]) == []


def test_generate_failure_keeps_stale_reasons(make_app):
    fake = FakeModel(script=[RuntimeError("模型故障")])
    app, ctx, pid, cid = _stale_chapter_setup(make_app, fake)
    r = TestClient(app).post(f"/api/projects/{pid}/chapters/{cid}/generate")
    assert r.status_code == 202
    row = ChaptersRepo(ctx.db).get(cid)
    assert row["status"] == "failed"
    assert len(json.loads(row["stale_reasons_json"])) == 1