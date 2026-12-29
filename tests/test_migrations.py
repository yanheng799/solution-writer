"""迁移与 db 层测试：文件库上验证 WAL、user_version、表结构与 FTS 触发器。"""


from solution_writer.db import init_db

T = "2026-12-28T00:00:00Z"


def _tables(db) -> set[str]:
    rows = db.conn().execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {r["name"] for r in rows}


def test_init_db_applies_migration_on_file_db(tmp_path):
    db = init_db(tmp_path / "data" / "test.db")
    conn = db.conn()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    tables = _tables(db)
    assert {"projects", "source_files", "chunks", "chunks_fts", "images", "app_meta"} <= tables


def test_init_db_is_idempotent(tmp_path):
    path = tmp_path / "data" / "test.db"
    init_db(path)
    db = init_db(path)  # 二次初始化不报错、不重复应用
    assert db.conn().execute("PRAGMA user_version").fetchone()[0] == 1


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
    conn.execute("INSERT INTO projects VALUES ('p1', '测试', ?, ?)", (T, T))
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
