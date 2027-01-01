"""params API 端点级测试（docs/m2-design.md §6.3/§9.4）。"""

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
    assert item["citations"] == []          # I5：结构化数组（原 citations_json 字符串）


def test_patch_value_sets_modified_and_keeps_original(make_app):
    # 审查修复 I2：§5.2 confirmed 改值 → modified，original_value 保留首次值
    app = make_app()
    pid = _pid(app)
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
    repo = ParamsRepo(app.state.ctx.db)
    item_id = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])[0]
    repo.update_item(item_id, status="confirmed")
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.patch(f"/api/projects/{pid}/params/{item_id}",
                        json={"value": "120"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["value"] == "120"
    assert body["status"] == "modified"                # §5.2：confirmed 改值 → modified
    assert body["original_value"] == "90"              # 首次抽取值保留（审计）
    # 再改一次：original_value 不被覆盖（保留首次）
    resp2 = client.patch(f"/api/projects/{pid}/params/{item_id}",
                         json={"value": "150"})
    assert resp2.json()["original_value"] == "90"


def test_patch_status_gate_and_validation(make_app):
    # 审查修复 I1/I7：stage 门禁 + 非法 status/UNIQUE 冲突 → 422
    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    ids = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"},
        {"canonical_name": "工期", "unit": "天", "value": "120"}])
    from fastapi.testclient import TestClient

    client = TestClient(app)
    # stage=materials 下 PATCH → 409 project_stage_invalid（审查修复 I1）
    r = client.patch(f"/api/projects/{pid}/params/{ids[0]}",
                     json={"status": "confirmed"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "project_stage_invalid"

    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
    # 非法 status 值 → 422（Literal 值域，不再撞 CHECK 500）
    r2 = client.patch(f"/api/projects/{pid}/params/{ids[0]}",
                      json={"status": "bogus"})
    assert r2.status_code == 422
    # UNIQUE 冲突（改成与既有行同元组）→ 422 validation_error（审查修复 I7）
    r3 = client.patch(f"/api/projects/{pid}/params/{ids[0]}",
                      json={"value": "120"})
    assert r3.status_code == 422
    assert r3.json()["error"]["code"] == "validation_error"


def test_confirm_requires_params_pending_stage(make_app):
    # 审查修复 I1：materials 阶段 confirm → 409（§6.2 只允许 params_pending）
    app = make_app()
    pid = _pid(app)
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/confirm",
                       json={"ack_empty": True})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "project_stage_invalid"


def test_get_params_structured_citations_and_conflict_group(make_app):
    # 审查修复 I5/I8：GET 返回结构化 citations + 逐项 conflict_group +
    # truncated 取最近一次成功抽取 run
    import json as _json

    app = make_app()
    pid = _pid(app)
    repo = ParamsRepo(app.state.ctx.db)
    cites = [{"citation": "[来源: 项目资料/需求书.pdf > 2.1 > #0]",
              "source_file_id": "f1", "heading_path": "2.1",
              "chunk_index": 0, "page_numbers": "3"}]
    repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90",
         "citations_json": _json.dumps(cites, ensure_ascii=False)},
        {"canonical_name": "工期", "unit": "天", "value": "120"}])
    from solution_writer.repositories.runs import RunsRepo
    run = RunsRepo(app.state.ctx.db).create(pid, "params_extract")
    RunsRepo(app.state.ctx.db).mark_finished(
        run["id"], "succeeded", meta_json=_json.dumps({"truncated": 7}))
    from fastapi.testclient import TestClient

    client = TestClient(app)
    body = client.get(f"/api/projects/{pid}/params").json()
    assert body["truncated"] == 7                       # 最近成功 run 的 meta
    by_value = {r["value"]: r for r in body["items"]}
    item90 = by_value["90"]
    assert isinstance(item90["citations"], list)        # 结构化解析而非原始字符串
    assert item90["citations"][0]["heading_path"] == "2.1"
    assert item90["conflict_group"] == "工期"           # 逐项冲突组派生（T-10）
    assert by_value["120"]["conflict_group"] == "工期"


def test_accept_all_candidates_to_confirmed(make_app):
    app = make_app()
    pid = _pid(app)
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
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
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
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
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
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
    ProjectRepo(app.state.ctx.db).set_stage(pid, "params_pending")
    from fastapi.testclient import TestClient

    client = TestClient(app)
    resp = client.post(f"/api/projects/{pid}/params/confirm", json={"ack_empty": False})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "params_empty"
    resp2 = client.post(f"/api/projects/{pid}/params/confirm", json={"ack_empty": True})
    assert resp2.status_code == 200
    assert resp2.json()["stage"] == "outline_pending"
