"""文件 API 测试（docs/m1-design.md §5.3 文件端点）。"""

from solution_writer.repositories.files import FileRepo

PDF_BYTES = b"%PDF-1.4 fake content"


def _upload(client, pid, name="需求书.pdf", category="project_material", content=PDF_BYTES):
    return client.post(
        f"/api/projects/{pid}/files",
        files={"file": (name, content, "application/pdf")},
        data={"category": category},
    )


def _add_pending_file(app, pid: str, name="需求书.pdf"):
    """直构 pending 文件行（M1-2 起上传端点自动触发解析，pending 前置改由此构造）。"""
    from solution_writer.db import new_id

    fid = new_id()
    dest = (app.state.settings.data_dir / "projects" / pid / "files" / fid / name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(PDF_BYTES)
    FileRepo(app.state.db).create(file_id=fid, project_id=pid,
                                  category="project_material", original_filename=name,
                                  stored_path=str(dest), file_size=len(PDF_BYTES),
                                  mime_type="application/pdf")
    return fid


def _create_project(client):
    return client.post("/api/projects", json={"name": "P"}).json()["id"]


def test_upload_202_and_stored_on_disk(client, tmp_path):
    pid = _create_project(client)
    resp = _upload(client, pid)
    assert resp.status_code == 202
    body = resp.json()
    assert body["parse_status"] == "pending"
    assert body["category"] == "project_material"
    expected = tmp_path / "data" / "projects" / pid / "files" / body["id"] / "需求书.pdf"
    assert expected.exists()
    assert expected.read_bytes() == PDF_BYTES


def test_upload_sanitizes_traversal_filename(client, tmp_path):
    pid = _create_project(client)
    body = _upload(client, pid, name="..\\..\\evil 需求.pdf").json()
    assert body["original_filename"] == "evil 需求.pdf"
    stored = tmp_path / "data" / "projects" / pid / "files" / body["id"]
    assert [p.name for p in stored.iterdir()] == ["evil 需求.pdf"]


def test_upload_invalid_category_422(client):
    pid = _create_project(client)
    resp = _upload(client, pid, category="wrong")
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_category"


def test_upload_unsupported_type_415(client):
    pid = _create_project(client)
    resp = _upload(client, pid, name="病毒.exe")
    assert resp.status_code == 415
    assert resp.json()["error"]["code"] == "unsupported_type"


def test_upload_empty_sanitized_name_422(client):
    pid = _create_project(client)
    resp = client.post(
        f"/api/projects/{pid}/files",
        files={"file": ("..\\..\\", PDF_BYTES, "application/pdf")},
        data={"category": "project_material"},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_filename"


def test_upload_illegal_filename_chars_422_no_residue(client, tmp_path):
    """Windows 非法字符（< > : " | ? *）→ 422，且不残留孤儿目录。"""
    pid = _create_project(client)
    resp = client.post(
        f"/api/projects/{pid}/files",
        files={"file": ("bad<v1>.pdf", PDF_BYTES, "application/pdf")},
        data={"category": "project_material"},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_filename"
    assert not (tmp_path / "data" / "projects" / pid / "files").exists() or not any(
        (tmp_path / "data" / "projects" / pid / "files").iterdir()
    )


def test_upload_too_large_413(make_app):
    from fastapi.testclient import TestClient

    client = TestClient(make_app(max_upload_bytes=10))
    pid = _create_project(client)
    resp = _upload(client, pid)
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "file_too_large"


def test_upload_project_not_found_404(client):
    resp = _upload(client, "missing")
    assert resp.status_code == 404


def test_list_files_with_counts(client):
    pid = _create_project(client)
    _upload(client, pid)
    _upload(client, pid, name="模板.docx", category="template")
    body = client.get(f"/api/projects/{pid}/files").json()
    assert body["total"] == 2
    item = body["items"][0]
    assert item["chunk_count"] == 0 and item["image_count"] == 0
    assert {"id", "category", "original_filename", "parse_status", "file_size",
            "chunk_count", "image_count", "created_at", "updated_at"} <= set(item)


def test_get_file_detail(client, app):
    pid = _create_project(client)
    fid = _add_pending_file(app, pid)
    body = client.get(f"/api/projects/{pid}/files/{fid}").json()
    assert body["parse_error_code"] is None
    assert body["middle_json_available"] is False
    assert "mineru_batch_id" in body


def test_get_file_404(client):
    pid = _create_project(client)
    assert client.get(f"/api/projects/{pid}/files/missing").status_code == 404


def test_delete_file_pending_409(client, app):
    pid = _create_project(client)
    fid = _add_pending_file(app, pid)          # M1-2 起 pending 前置直构（上传即触发解析）
    resp = client.delete(f"/api/projects/{pid}/files/{fid}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "file_busy"


def test_delete_file_completed_204_removes_disk(client, app, tmp_path):
    pid = _create_project(client)
    fid = _upload(client, pid).json()["id"]
    FileRepo(app.state.db).update(fid, parse_status="completed")
    resp = client.delete(f"/api/projects/{pid}/files/{fid}")
    assert resp.status_code == 204
    assert not (tmp_path / "data" / "projects" / pid / "files" / fid).exists()


def test_markdown_not_completed_409(client):
    pid = _create_project(client)
    fid = _upload(client, pid).json()["id"]
    resp = client.get(f"/api/projects/{pid}/files/{fid}/markdown")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "parse_not_completed"


def test_markdown_completed_200(client, app, tmp_path):
    pid = _create_project(client)
    fid = _upload(client, pid).json()["id"]
    md_path = tmp_path / "data" / "projects" / pid / "files" / fid / "parsed" / "full.md"
    md_path.parent.mkdir(parents=True)
    md_path.write_text("# 标题\n正文", encoding="utf-8")
    FileRepo(app.state.db).update(fid, parse_status="completed", markdown_path=str(md_path))
    resp = client.get(f"/api/projects/{pid}/files/{fid}/markdown")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert "# 标题" in resp.text


# ------------------------------------------- reparse（M1-6，§5.3）

def test_reparse_failed_file_202_resets(make_app):
    import asyncio

    from fastapi.testclient import TestClient

    from solution_writer.events import subscribe
    from solution_writer.parser.mineru import MinerUError
    from solution_writer.services.ingest import parse_file
    from tests.fakes import FakeProvider
    from tests.test_sse_endpoint import _add_file

    fake = FakeProvider(submit_error=MinerUError("第一次失败", category="internal_error"))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid = _add_file(app, pid)
    asyncio.run(parse_file(app, fid))
    assert FileRepo(app.state.db).get(fid)["parse_status"] == "failed"
    q = subscribe(app, pid)

    fake._submit_error = None                              # 第二次解析可成功
    resp = client.post(f"/api/projects/{pid}/files/{fid}/reparse")
    assert resp.status_code == 202
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"              # background 重走全流程成功
    assert row["parse_error_code"] is None
    evt, payload = q.get_nowait()
    assert evt == "file.parse.status" and payload["parse_status"] == "uploaded"

    fake._submit_error = None                              # 第二次解析可成功
    resp = client.post(f"/api/projects/{pid}/files/{fid}/reparse")
    assert resp.status_code == 202
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"              # background 重走全流程成功
    assert row["parse_error_code"] is None
    evt, payload = q.get_nowait()
    assert evt == "file.parse.status" and payload["parse_status"] == "uploaded"


def test_reparse_non_failed_409(client, app):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid_pending = _add_pending_file(app, pid)
    resp = client.post(f"/api/projects/{pid}/files/{fid_pending}/reparse")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "parse_not_failed"
    fid_done = _add_pending_file(app, pid, name="b.pdf")
    FileRepo(app.state.db).update(fid_done, parse_status="completed")
    assert client.post(f"/api/projects/{pid}/files/{fid_done}/reparse").status_code == 409
    fid_up = _add_pending_file(app, pid, name="c.pdf")
    FileRepo(app.state.db).update(fid_up, parse_status="uploaded")
    assert client.post(f"/api/projects/{pid}/files/{fid_up}/reparse").status_code == 409


def test_reparse_missing_404(client):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    resp = client.post(f"/api/projects/{pid}/files/missing/reparse")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "file_not_found"
