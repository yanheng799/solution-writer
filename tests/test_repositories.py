"""repository 层测试：项目/文件/切块/图片四个仓储的基本行为。"""

import pytest

from solution_writer.db import init_db
from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.images import ImageRepo
from solution_writer.repositories.projects import ProjectRepo

T = "2026-12-28T00:00:00Z"


@pytest.fixture()
def db(tmp_path):
    return init_db(tmp_path / "data" / "test.db")


@pytest.fixture()
def pid(db):
    return ProjectRepo(db).create("特高压组塔方案")["id"]


def _file(db, pid, fid="f1", status="completed", markdown_path=None):
    repo = FileRepo(db)
    f = repo.create(
        file_id=fid,
        project_id=pid,
        category="project_material",
        original_filename="需求书.pdf",
        stored_path=f"data/projects/{pid}/files/{fid}/需求书.pdf",
        file_size=123,
        mime_type="application/pdf",
    )
    if status != f["parse_status"]:  # create 恒为 pending，非 pending 经状态更新设置
        repo.update(fid, parse_status=status, markdown_path=markdown_path)
    return f


# ── projects ──────────────────────────────────────────


def test_project_create_and_get(db):
    p = ProjectRepo(db).create("特高压组塔方案")
    assert p["name"] == "特高压组塔方案"
    assert p["id"] and p["created_at"].endswith("Z")
    assert ProjectRepo(db).get(p["id"])["name"] == "特高压组塔方案"


def test_project_list_ordered_desc(db):
    repo = ProjectRepo(db)
    a = repo.create("项目A")
    b = repo.create("项目B")
    assert [p["id"] for p in repo.list()] == [b["id"], a["id"]]


def test_project_update_name(db, pid):
    repo = ProjectRepo(db)
    assert repo.update(pid, name="新名字")["name"] == "新名字"


def test_project_delete_cascades(db, pid):
    _file(db, pid)
    conn = db.conn()
    ProjectRepo(db).delete(pid)
    assert conn.execute("SELECT COUNT(*) FROM source_files").fetchone()[0] == 0


def test_project_file_stats(db, pid):
    _file(db, pid, "f1", status="completed")
    _file(db, pid, "f2", status="failed")
    _file(db, pid, "f3", status="failed")
    stats = ProjectRepo(db).file_stats(pid)
    assert stats["total"] == 3
    assert stats["by_parse_status"] == {"completed": 1, "failed": 2}


# ── files ─────────────────────────────────────────────


def test_file_create_and_get(db, pid):
    f = _file(db, pid)
    got = FileRepo(db).get(f["id"])
    assert got["original_filename"] == "需求书.pdf"
    assert got["parse_status"] == "completed"
    assert got["parse_error_code"] is None


def test_file_list_with_counts(db, pid):
    _file(db, pid, "f1")
    ChunkRepo(db).bulk_insert(
        pid, "f1", [{"chunk_index": 0, "heading_path": "h", "text": "内容一"}]
    )
    ImageRepo(db).bulk_create(pid, "f1", [
        {"zip_entry_name": "images/a.jpg", "stored_path": "x/images/a.jpg",
         "markdown_ref": None, "chunk_index": None, "page_no": None}],
        chunk_rowids={})
    items = FileRepo(db).list_by_project(pid)
    assert len(items) == 1
    assert items[0]["chunk_count"] == 1
    assert items[0]["image_count"] == 1


def test_file_list_empty_project(db, pid):
    assert FileRepo(db).list_by_project(pid) == []


def test_file_update_allowed_columns(db, pid):
    _file(db, pid, "f1", status="pending")
    repo = FileRepo(db)
    repo.update("f1", parse_status="failed", parse_error_code="internal_error")
    assert repo.get("f1")["parse_status"] == "failed"
    with pytest.raises(ValueError):
        repo.update("f1", original_filename="改名")  # 不允许改业务字段


def test_file_update_with_no_fields_is_noop(db, pid):
    _file(db, pid, "f1", status="pending")
    assert FileRepo(db).update("f1")["parse_status"] == "pending"  # 零字段不生成非法 SQL


def test_file_count_non_terminal(db, pid):
    _file(db, pid, "f1", status="pending")
    _file(db, pid, "f2", status="completed")
    _file(db, pid, "f3", status="failed")
    assert FileRepo(db).count_non_terminal(pid) == 1


def test_file_delete(db, pid):
    _file(db, pid, "f1")
    FileRepo(db).delete("f1")
    assert FileRepo(db).get("f1") is None


# ── chunks ────────────────────────────────────────────


def test_chunk_bulk_insert_and_fts(db, pid):
    _file(db, pid, "f1")  # chunks.source_file_id 外键需要父行
    ChunkRepo(db).bulk_insert(
        pid, "f1",
        [
            {"chunk_index": 0, "heading_path": "1.1", "text": "核心交换机选型说明"},
            {"chunk_index": 1, "heading_path": "1.2", "text": "工期九十天"},
        ],
    )
    rows = [r[0] for r in db.conn().execute(
        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH '交换机'"
    ).fetchall()]
    assert rows == [1]


def test_chunk_delete_by_file(db, pid):
    _file(db, pid, "f1")
    ChunkRepo(db).bulk_insert(pid, "f1", [{"chunk_index": 0, "heading_path": "", "text": "内容"}])
    ChunkRepo(db).delete_by_file("f1")
    assert db.conn().execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
    assert db.conn().execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH '内容'"
    ).fetchone()[0] == 0


# ── images ────────────────────────────────────────────


def test_image_create_list_get(db, pid):
    # 死方法 create/next_id 已删（#10）：写入统一走 bulk_create
    _file(db, pid, "f1")
    rowids = ChunkRepo(db).bulk_insert(pid, "f1", [{"chunk_index": 0, "heading_path": "", "text": "t"}])
    ImageRepo(db).bulk_create(pid, "f1", [
        {"zip_entry_name": "images/a.jpg", "stored_path": "x/images/a.jpg",
         "markdown_ref": "![a](images/a.jpg)", "width": 800, "height": 600,
         "page_no": 3, "chunk_index": 0}], chunk_rowids=rowids)
    items = ImageRepo(db).list_by_project(pid)
    assert len(items) == 1
    assert items[0]["chunk_id"] == rowids[0]
    assert ImageRepo(db).get(items[0]["id"])["zip_entry_name"] == "images/a.jpg"
    assert ImageRepo(db).get("missing") is None


def test_bulk_insert_returns_rowid_map(db, pid):
    _file(db, pid, "f1")  # 外键需要父行
    repo = ChunkRepo(db)
    rows = [{"chunk_index": i, "heading_path": "h", "text": f"正文{i}内容", "page_numbers": "",
             "char_start": 0, "char_end": 0} for i in range(3)]
    mapping = repo.bulk_insert(pid, "f1", rows)
    assert sorted(mapping) == [0, 1, 2] and len(set(mapping.values())) == 3
    # rowid 即 chunks.id（FTS 外部内容锚点）
    got = db.conn().execute(
        "SELECT id FROM chunks WHERE source_file_id='f1' AND chunk_index=1").fetchone()[0]
    assert mapping[1] == got


def test_image_bulk_create(db, pid):
    _file(db, pid, "f1")
    mapping = ChunkRepo(db).bulk_insert(pid, "f1", [
        {"chunk_index": 0, "heading_path": "h", "text": "正文内容若干字", "page_numbers": "",
         "char_start": 0, "char_end": 0}])
    repo = ImageRepo(db)
    rows = [{"zip_entry_name": "images/a.jpg", "stored_path": "/x/a.jpg",
             "markdown_ref": "images/a.jpg", "chunk_index": 0, "page_no": 1},
            {"zip_entry_name": "images/b.png", "stored_path": "/x/b.png",
             "markdown_ref": None, "chunk_index": None, "page_no": None}]
    repo.bulk_create(pid, "f1", rows, chunk_rowids=mapping)
    got = db.conn().execute(
        "SELECT zip_entry_name, chunk_id FROM images ORDER BY zip_entry_name").fetchall()
    assert got[0]["zip_entry_name"] == "images/a.jpg" and got[0]["chunk_id"] == mapping[0]
    assert got[1]["chunk_id"] is None
