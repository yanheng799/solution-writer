"""SQLite 连接管理与迁移执行（D15 存储层基础设施）。

约定（docs/m1-design.md §7.3）：
- WAL 为库级持久属性，仅在库创建/迁移前由 init_db 设置一次（事务外）；
- 每连接 PRAGMA foreign_keys=ON 与 busy_timeout=5000；
- 迁移按文件名序执行，每文件一个事务，文件内不写 PRAGMA；
- 连接线程级复用（threading.local），FastAPI def 路由跑在线程池中各自持有连接。
"""

import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def new_id() -> str:
    """uuid4 hex 主键（设计 §7.1 T-2）。"""
    return uuid.uuid4().hex


def utc_now() -> str:
    """ISO8601 UTC 时间戳（设计 §7.1 T-4：YYYY-MM-DDTHH:MM:SSZ）。"""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """线程级 SQLite 连接池（每线程一连接，autocommit 模式）。"""

    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        self._local = threading.local()

    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = conn
        return conn


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path) -> None:
    """按文件名序应用未执行的迁移，每文件一个事务。

    版本号 = 文件序号 + 1（000_init.sql → user_version 1，001_xxx.sql → 2 …）。
    """
    applied = conn.execute("PRAGMA user_version").fetchone()[0]
    files = sorted(migrations_dir.glob("*.sql"))
    for ordinal, path in enumerate(files, start=1):
        if ordinal <= applied:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.executescript(
                f"BEGIN;\n{sql}\nPRAGMA user_version = {ordinal};\nCOMMIT;"
            )
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def init_db(db_path: Path, migrations_dir: Path = _MIGRATIONS_DIR) -> Database:
    """创建/打开库：设置 WAL（持久属性，事务外）、应用迁移、返回连接管理器。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    setup = sqlite3.connect(db_path)
    setup.execute("PRAGMA journal_mode = WAL")
    setup.close()
    db = Database(db_path)
    apply_migrations(db.conn(), migrations_dir)
    return db
