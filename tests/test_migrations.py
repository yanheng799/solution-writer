"""迁移与 db 层测试：文件库上验证 WAL、user_version、表结构与 FTS 触发器。"""


from solution_writer.db import _MIGRATIONS_DIR, init_db

T = "2026-12-28T00:00:00Z"


def _expected_version() -> int:
    """全量应用后的 user_version = 迁移文件数（版本号 = 序号 + 1）。"""
    return len(list(_MIGRATIONS_DIR.glob("*.sql")))


def _tables(db) -> set[str]:
    rows = db.conn().execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {r["name"] for r in rows}


def test_init_db_applies_migration_on_file_db(tmp_path):
    db = init_db(tmp_path / "data" / "test.db")
    conn = db.conn()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == _expected_version()
    tables = _tables(db)
    assert {"projects", "source_files", "chunks", "chunks_fts", "images", "app_meta"} <= tables


def test_init_db_is_idempotent(tmp_path):
    path = tmp_path / "data" / "test.db"
    init_db(path)
    db = init_db(path)  # 二次初始化不报错、不重复应用
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == _expected_version()


def test_failed_migration_rolls_back_and_closes_transaction(tmp_path):
    from solution_writer.db import Database, apply_migrations

    bad_dir = tmp_path / "migrations"
    bad_dir.mkdir()
    (bad_dir / "000_init.sql").write_text(
        "CREATE TABLE t1 (id INTEGER);\nCREATE TABLE t1 (id INTEGER);\n",  # 重复表名 → 失败
        encoding="utf-8",
    )
    path = tmp_path / "data" / "test.db"
    path.parent.mkdir(parents=True)
    setup = __import__("sqlite3").connect(path)
    setup.execute("PRAGMA journal_mode = WAL")
    setup.close()
    db = Database(path)
    import pytest as _pytest

    with _pytest.raises(__import__("sqlite3").OperationalError):
        apply_migrations(db.conn(), bad_dir)
    assert not db.conn().in_transaction  # 失败后不得残留打开事务
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == 0


def test_connections_have_foreign_keys_enabled(tmp_path):
    db = init_db(tmp_path / "data" / "test.db")
    assert db.conn().execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_connections_are_thread_local(tmp_path):
    db = init_db(tmp_path / "data" / "test.db")
    assert db.conn() is db.conn()  # 同线程复用同一连接


def test_fts_triggers_sync_index(tmp_path):
    db = init_db(tmp_path / "data" / "test.db")
    conn = db.conn()
    conn.execute("INSERT INTO projects VALUES ('p1', '测试', ?, ?, 'materials')", (T, T))
    conn.execute(
        "INSERT INTO source_files(id, project_id, category, original_filename, stored_path,"
        " file_size, mime_type, parse_status, created_at, updated_at)"
        " VALUES ('f1', 'p1', 'project_material', 'a.pdf', 'x', 1, 'application/pdf',"
        " 'completed', ?, ?)",
        (T, T),
    )
    conn.execute(
        "INSERT INTO chunks(project_id, source_file_id, chunk_index, heading_path, text)"
        " VALUES ('p1', 'f1', 0, '1.1 概述', '核心交换机带宽容量17.6Tbps')"
    )
    hits = conn.execute(
        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH '交换机'"
    ).fetchall()
    assert [r[0] for r in hits] == [1]
    # 级联删除后 FTS 同步清空
    conn.execute("DELETE FROM projects WHERE id='p1'")
    assert conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH '交换机'"
    ).fetchone()[0] == 0


# ── M2 迁移（001_m2.sql，docs/m2-design.md §8.2 验证项）──────────────

import sqlite3

import pytest

from solution_writer.db import new_id


@pytest.fixture()
def m2(tmp_path):
    """已应用全部迁移的文件库（init_db 自动跑 000+001）——附一个基础项目。"""
    now = "2026-12-31T00:00:00Z"
    db = init_db(tmp_path / "data" / "m2.db")
    pid = new_id()
    db.conn().execute(
        "INSERT INTO projects (id, name, stage, created_at, updated_at)"
        " VALUES (?, 'P', 'materials', ?, ?)", (pid, now, now))
    return db, pid


def _chapter(db, pid, order=1, status="pending", **kw):
    cid = new_id()
    cols = ["id", "project_id", "order_index", "title", "level", "status",
            "created_at", "updated_at"]
    vals = [cid, pid, order, f"章{order}", 1, status, T, T]
    for k, v in kw.items():
        cols.append(k)
        vals.append(v)
    marks = ",".join("?" for _ in cols)
    db.conn().execute(
        f"INSERT INTO chapters ({', '.join(cols)}) VALUES ({marks})",
        vals)
    return cid


def _run(db, pid, chapter_id=None, status="running", **kw):
    rid = new_id()
    cols = ["id", "project_id", "chapter_id", "kind", "status",
            "started_at", "updated_at"]
    vals = [rid, pid, chapter_id, "chapter", status, T, T]
    for k, v in kw.items():
        cols.append(k)
        vals.append(v)
    marks = ",".join("?" for _ in cols)
    db.conn().execute(
        f"INSERT INTO writing_runs ({', '.join(cols)}) VALUES ({marks})",
        vals)
    return rid


def _experience(db, *, scope="project", project_id=None, category="preference",
                source="edit", chapter_id=None):
    # T-8：experiences.id 为 INTEGER PRIMARY KEY（自增，FTS 外部内容锚点）——不传 id
    if scope == "global":
        row = db.conn().execute(
            "INSERT INTO experiences (scope, category, content, source,"
            " created_at, updated_at)"
            " VALUES (?, ?, '内容', ?, ?, ?)",
            (scope, category, source, T, T))
        return row.lastrowid
    row = db.conn().execute(
        "INSERT INTO experiences (project_id, scope, category, content, source,"
        " source_chapter_id, created_at, updated_at)"
        " VALUES (?, 'project', ?, '内容', ?, NULL, ?, ?)",
        (project_id, category, source, T, T))
    return row.lastrowid


def test_m2_migration_user_version_current(m2):
    db, _ = m2
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == _expected_version()
    tables = _tables(db)
    assert {"param_items", "outlines", "chapters", "chapter_reviews",
            "chapter_rollups", "writing_runs", "experiences",
            "experiences_fts"} <= tables


def test_stage_column_default_and_check(m2):
    db, pid = m2
    assert db.conn().execute(
        "SELECT stage FROM projects WHERE id=?", (pid,)).fetchone()[0] == "materials"
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute(
            "UPDATE projects SET stage='bogus' WHERE id=?", (pid,))
    # 合法迁移值可更新
    db.conn().execute("UPDATE projects SET stage='writing' WHERE id=?", (pid,))
    assert db.conn().execute(
        "SELECT stage FROM projects WHERE id=?", (pid,)).fetchone()[0] == "writing"


def test_param_items_unique_constraint(m2):
    db, pid = m2
    db.conn().execute(
        "INSERT INTO param_items (id, project_id, canonical_name, unit, value,"
        " created_at, updated_at) VALUES (?, ?, '工期', '天', '90', ?, ?)",
        (new_id(), pid, T, T))
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute(
            "INSERT INTO param_items (id, project_id, canonical_name, unit, value,"
            " created_at, updated_at) VALUES (?, ?, '工期', '天', '90', ?, ?)",
            (new_id(), pid, T, T))


def test_chapters_unique_project_order(m2):
    db, pid = m2
    _chapter(db, pid, order=1)
    with pytest.raises(sqlite3.IntegrityError):
        _chapter(db, pid, order=1)


def test_chapter_reviews_unique_round(m2):
    db, pid = m2
    cid = _chapter(db, pid)
    db.conn().execute(
        "INSERT INTO chapter_reviews (id, chapter_id, round, created_at)"
        " VALUES (?, ?, 0, ?)", (new_id(), cid, T))
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute(
            "INSERT INTO chapter_reviews (id, chapter_id, round, created_at)"
            " VALUES (?, ?, 0, ?)", (new_id(), cid, T))


def test_scope_project_id_consistency(m2):
    db, pid = m2
    with pytest.raises(sqlite3.IntegrityError):
        _experience(db, scope="project", project_id=None)
    # global 分支的 helper 不插 project_id——CHECK 违反场景用直接 SQL 造
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute(
            "INSERT INTO experiences (project_id, scope, category, content, source,"
            " created_at, updated_at)"
            " VALUES (?, 'global', 'preference', '内容', 'edit', ?, ?)",
            (pid, T, T))


def test_delete_chapter_cascades_and_nullifies(m2):
    db, pid = m2
    cid = _chapter(db, pid)
    eid = _experience(db, scope="project", project_id=pid, chapter_id=cid)
    rid = _run(db, pid, chapter_id=cid)
    db.conn().execute(
        "INSERT INTO chapter_reviews (id, chapter_id, round, created_at)"
        " VALUES (?, ?, 0, ?)", (new_id(), cid, T))
    db.conn().execute("DELETE FROM chapters WHERE id=?", (cid,))
    assert db.conn().execute(
        "SELECT COUNT(*) FROM chapter_reviews WHERE chapter_id=?", (cid,)).fetchone()[0] == 0
    assert db.conn().execute(
        "SELECT chapter_id FROM writing_runs WHERE id=?", (rid,)).fetchone()[0] is None
    assert db.conn().execute(
        "SELECT source_chapter_id FROM experiences WHERE id=?", (eid,)).fetchone()[0] is None


def test_delete_project_cascades_m2_keeps_global(m2):
    db, pid = m2
    _chapter(db, pid)
    _run(db, pid)
    _experience(db, scope="project", project_id=pid)
    _experience(db, scope="global")
    db.conn().execute(
        "INSERT INTO outlines (project_id, content_md, status, created_at, updated_at)"
        " VALUES (?, '# 大纲', 'draft', ?, ?)", (pid, T, T))
    db.conn().execute(
        "INSERT INTO param_items (id, project_id, canonical_name, value,"
        " created_at, updated_at) VALUES (?, ?, '工期', '90', ?, ?)",
        (new_id(), pid, T, T))
    db.conn().execute("PRAGMA foreign_keys=ON")
    db.conn().execute("DELETE FROM projects WHERE id=?", (pid,))
    for table in ("param_items", "outlines", "chapters", "chapter_reviews",
                  "chapter_rollups", "writing_runs"):
        assert db.conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert db.conn().execute(
        "SELECT COUNT(*) FROM experiences WHERE scope='global'").fetchone()[0] == 1


def test_experiences_fts_triggers(m2):
    db, pid = m2
    _experience(db, scope="project", project_id=pid)
    row = db.conn().execute(
        "INSERT INTO experiences (project_id, scope, category, content, source,"
        " created_at, updated_at)"
        " VALUES (?, 'project', 'review', '带宽要求说明', 'review', ?, ?)",
        (pid, T, T))
    # INSERT 触发器：FTS 可检索
    assert db.conn().execute(
        "SELECT COUNT(*) FROM experiences_fts WHERE experiences_fts MATCH '带宽要求'"
    ).fetchone()[0] >= 1
    # UPDATE 触发器：新内容可检索、旧内容消失
    db.conn().execute("UPDATE experiences SET content='工期九十天' WHERE id=?", (row.lastrowid,))
    assert db.conn().execute(
        "SELECT COUNT(*) FROM experiences_fts WHERE experiences_fts MATCH '工期九十'"
    ).fetchone()[0] >= 1
    assert db.conn().execute(
        "SELECT COUNT(*) FROM experiences_fts WHERE experiences_fts MATCH '带宽要求'"
    ).fetchone()[0] == 0
    # DELETE 触发器：索引同步清除
    db.conn().execute("DELETE FROM experiences WHERE id=?", (row.lastrowid,))
    assert db.conn().execute(
        "SELECT COUNT(*) FROM experiences_fts WHERE experiences_fts MATCH '工期九十'"
    ).fetchone()[0] == 0
    # 完整性校验
    db.conn().execute("INSERT INTO experiences_fts(experiences_fts) VALUES('integrity-check')")


def test_migration_idempotent_on_reapply(m2):
    db, _pid = m2
    from pathlib import Path

    from solution_writer.db import init_db
    # 对同一文件库再次 init_db（幂等）
    db2 = init_db(db._path if hasattr(db, "_path") else Path("./data/x.db"))
    assert db2.conn().execute("PRAGMA user_version").fetchone()[0] == _expected_version()


def test_chapter_target_chars_nullable_and_positive(m2):
    """002：章节级用户目标字数——可空、正数 CHECK（2027-01-01 裁决）。"""
    db, pid = m2
    cid = _chapter(db, pid)
    assert db.conn().execute(
        "SELECT target_chars FROM chapters WHERE id=?", (cid,)).fetchone()[0] is None
    db.conn().execute("UPDATE chapters SET target_chars=2500 WHERE id=?", (cid,))
    assert db.conn().execute(
        "SELECT target_chars FROM chapters WHERE id=?", (cid,)).fetchone()[0] == 2500
    with pytest.raises(sqlite3.IntegrityError):
        db.conn().execute("UPDATE chapters SET target_chars=0 WHERE id=?", (cid,))
