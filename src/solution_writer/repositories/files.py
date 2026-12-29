"""source_files repository——source_files 表的全部 SQL（D15）。"""

from solution_writer.db import Database, utc_now
from solution_writer.domain.models import BUSY_STATUSES

#: 兼容别名（历史名；语义见 domain.models.BUSY_STATUSES）
NON_TERMINAL_STATUSES = BUSY_STATUSES

#: 允许通过 update() 修改的列（业务/归属字段一经创建不可变）
_UPDATABLE = (
    "parse_status",
    "parse_error_code",
    "parse_error_message",
    "mineru_batch_id",
    "mineru_task_id",
    "full_zip_url",
    "markdown_path",
    "middle_json_path",
    "parse_started_at",
    "parse_finished_at",
)


class FileRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        file_id: str,
        project_id: str,
        category: str,
        original_filename: str,
        stored_path: str,
        file_size: int,
        mime_type: str,
    ) -> dict:
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO source_files (id, project_id, category, original_filename,"
            " stored_path, file_size, mime_type, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, project_id, category, original_filename, stored_path,
             file_size, mime_type, now, now),
        )
        return self.get(file_id)  # type: ignore[return-value]

    def get(self, file_id: str) -> dict | None:
        """单文件行，附 chunk_count / image_count 聚合（与 list_by_project 字段对齐）。"""
        row = self._db.conn().execute(
            "SELECT f.*,"
            " (SELECT COUNT(*) FROM chunks c WHERE c.source_file_id = f.id) AS chunk_count,"
            " (SELECT COUNT(*) FROM images i WHERE i.source_file_id = f.id) AS image_count"
            " FROM source_files f WHERE f.id = ?",
            (file_id,),
        ).fetchone()
        return dict(row) if row else None

    def list_by_project(self, project_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT f.*,"
            " (SELECT COUNT(*) FROM chunks c WHERE c.source_file_id = f.id) AS chunk_count,"
            " (SELECT COUNT(*) FROM images i WHERE i.source_file_id = f.id) AS image_count"
            " FROM source_files f WHERE f.project_id = ? ORDER BY f.created_at, f.rowid",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def update(self, file_id: str, **fields) -> dict | None:
        if not fields:
            return self.get(file_id)
        unknown = set(fields) - set(_UPDATABLE)
        if unknown:
            raise ValueError(f"不可更新字段: {sorted(unknown)}")
        assignments = ", ".join(f"{col} = ?" for col in fields)
        params = [*fields.values(), utc_now(), file_id]
        self._db.conn().execute(
            f"UPDATE source_files SET {assignments}, updated_at = ? WHERE id = ?",
            params,
        )
        return self.get(file_id)

    def count_non_terminal(self, project_id: str) -> int:
        placeholders = ", ".join("?" for _ in NON_TERMINAL_STATUSES)
        return self._db.conn().execute(
            f"SELECT COUNT(*) FROM source_files WHERE project_id = ?"
            f" AND parse_status IN ({placeholders})",
            (project_id, *NON_TERMINAL_STATUSES),
        ).fetchone()[0]

    def delete(self, file_id: str) -> None:
        self._db.conn().execute("DELETE FROM source_files WHERE id = ?", (file_id,))

    def list_all(self) -> list[dict]:
        """全表扫描（启动对账用；含 chunk_count/image_count 聚合与 list_by_project 对齐）。"""
        rows = self._db.conn().execute(
            "SELECT f.*,"
            " (SELECT COUNT(*) FROM chunks c WHERE c.source_file_id = f.id) AS chunk_count,"
            " (SELECT COUNT(*) FROM images i WHERE i.source_file_id = f.id) AS image_count"
            " FROM source_files f ORDER BY f.rowid",
        ).fetchall()
        return [dict(r) for r in rows]
