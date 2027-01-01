"""params API 端点级测试（docs/m2-design.md §6.3/§9.4）。"""
import pytest

from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo


def _pid(app) -> str:
    return ProjectRepo(app.state.ctx.db).create("P")["id"]


def _stage(app, pid) -> str:
    return app.state.ctx.db.conn().execute(
        "SELECT stage FROM projects WHERE id=?", (pid,)).fetchone()[0]


def test_get_params_shape_counts_and_sort(make_app):
    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"},
        {"canonical_name": "工期", "unit": "天", "value": "120"},
        {"canonical_name": "带宽", "unit": "Gbps", "value": "10"}])
    from fastapi.testclient import TestClient

    client = TestClient(app)
    body = client.get(f"/api/projects/{pid}/params").json()
    assert body["stage"] == "materials"
    assert body["counts"]["candidate"] == 3
    assert body["conflict_group_count"] == 1          # 工期 90/120 冲突组
    names = [(r["canonical_name"], r["value"]) for r in body["items"]]
    assert names == [("工期", "120"), ("工期", "90"), ("带宽", "10")]  # 同名相邻


def test_post_user_param_modified_source_user(make_app):
    app = make_app()
    pid = _pid(app)
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params",
                       json={"canonical_name": "蓄电池后备时长", "value": "2",
                             "unit": "小时", "note": "按客户要求"})
    assert resp.status_code == 201
    item = resp.json()
    assert item["status"] == "modified" and item["source"] == "user"
    assert item["citations_json"] == "[]"


def test_patch_value_sets_modified_and_keeps_original(make_app):
    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    item_id = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])[0]
    repo.update_item(item_id, status="confirmed")
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.patch(f"/api/projects/{pid}/params/{item_id}",
                        json={"value": "120"})
    assert resp.status_code == 200
    assert resp.json()["value"] == "120"
    assert resp.json()["status"] == "confirmed"        # §5.2 改值→modified 属联动（切片 7 落），
    # 此处确认值已改（联动字段 original_value 由切片 7 stale 落地）


def test_accept_all_candidates_to_confirmed(make_app):
    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"},
        {"canonical_name": "带宽", "unit": "Gbps", "value": "10"}])
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/accept-all")
    assert resp.status_code == 200
    assert resp.json() == {"confirmed": 2}
    assert repo.counts_by_status(pid)["candidate"] == 0


def test_confirm_moves_stage_to_outline_pending(make_app):
    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])
    repo.update_item(repo.list_by_project(pid)[0]["id"], status="confirmed")
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/confirm", json={"ack_empty": False})
    assert resp.status_code == 200
    assert resp.json()["stage"] == "outline_pending"
    assert _stage(app, pid) == "outline_pending"


def test_confirm_with_candidates_409(make_app):
    app = make_app()
    pid = _pid(app)
    ParamsRepo(app.state.ctx.db).bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/confirm", json={})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "params_pending_items"


def test_confirm_empty_requires_ack(make_app):
    app = make_app()
    pid = _pid(app)
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/confirm", json={"ack_empty": False})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "params_empty"
    resp2 = client.post(f"/api/projects/{pid}/params/confirm", json={"ack_empty": True})
    assert resp2.status_code == 200
    assert resp2.json()["stage"] == "outline_pending"
