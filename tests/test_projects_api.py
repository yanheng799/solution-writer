"""项目 API 测试（docs/m1-design.md §5.3 项目端点 + §5.4 错误格式）。"""

from solution_writer.repositories.files import FileRepo


def test_create_project_201(client):
    resp = client.post("/api/projects", json={"name": "特高压组塔方案"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "特高压组塔方案"
    assert body["id"] and body["created_at"].endswith("Z") and body["updated_at"]
    assert set(body) == {"id", "name", "stage", "created_at", "updated_at"}  # D24：无需求字段；M2 加 stage


def test_create_project_empty_name_422(client):
    resp = client.post("/api/projects", json={"name": ""})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_list_projects(client):
    client.post("/api/projects", json={"name": "项目A"})
    client.post("/api/projects", json={"name": "项目B"})
    body = client.get("/api/projects").json()
    assert body["total"] == 2
    assert [p["name"] for p in body["items"]] == ["项目B", "项目A"]


def test_get_project_detail_with_file_stats(client, app):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    repo = FileRepo(app.state.ctx.db)
    repo.create(
        file_id="f1", project_id=pid, category="project_material",
        original_filename="a.pdf", stored_path="x", file_size=1, mime_type="application/pdf",
    )
    repo.update("f1", parse_status="completed")
    repo.create(
        file_id="f2", project_id=pid, category="template",
        original_filename="t.docx", stored_path="y", file_size=1,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    repo.update("f2", parse_status="failed")
    body = client.get(f"/api/projects/{pid}").json()
    assert body["files"]["total"] == 2
    assert body["files"]["by_parse_status"] == {"completed": 1, "failed": 1}


def test_get_project_404_envelope(client):
    resp = client.get("/api/projects/missing")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "project_not_found"


def test_patch_project_name(client):
    pid = client.post("/api/projects", json={"name": "旧名"}).json()["id"]
    body = client.patch(f"/api/projects/{pid}", json={"name": "新名"}).json()
    assert body["name"] == "新名"


def test_patch_project_empty_name_422(client):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    assert client.patch(f"/api/projects/{pid}", json={"name": ""}).status_code == 422


def test_delete_project_204(client):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_delete_project_busy_409(client, app):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    # M1-2 起上传即触发解析，pending 前置改为直构文件行
    from solution_writer.db import new_id
    from solution_writer.repositories.files import FileRepo

    fid = new_id()
    dest = (app.state.ctx.settings.data_dir / "projects" / pid / "files" / fid / "需求书.pdf")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"%PDF-1.4")
    FileRepo(app.state.ctx.db).create(file_id=fid, project_id=pid,
                                  category="project_material", original_filename="需求书.pdf",
                                  stored_path=str(dest), file_size=8,
                                  mime_type="application/pdf")
    busy = client.delete(f"/api/projects/{pid}")
    assert busy.status_code == 409
    assert busy.json()["error"]["code"] == "project_busy"


def test_delete_project_removes_disk_tree(client, app, tmp_path):
    """项目内全终态文件 → DELETE 204 → data/projects/{pid}/ 目录消失。"""
    from solution_writer.repositories.files import FileRepo

    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid = client.post(
        f"/api/projects/{pid}/files",
        files={"file": ("a.pdf", b"%PDF", "application/pdf")},
        data={"category": "project_material"},
    ).json()["id"]
    FileRepo(app.state.ctx.db).update(fid, parse_status="completed")
    assert (tmp_path / "data" / "projects" / pid).exists()
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert not (tmp_path / "data" / "projects" / pid).exists()


def test_internal_error_envelope(make_app, monkeypatch):
    """§5.4 契约：未预期异常 → 500 internal_error，不泄漏栈。"""
    from fastapi.testclient import TestClient

    from solution_writer.api import projects as projects_api

    def boom(self, project_id):
        raise RuntimeError("意外炸了")

    monkeypatch.setattr(projects_api.ProjectRepo, "get", boom)
    client = TestClient(make_app(), raise_server_exceptions=False)
    resp = client.get("/api/projects/whatever")
    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "internal_error"
    assert "意外炸了" not in resp.text
