"""outlines repository——大纲单行读写（docs/m2-design.md §4/T-9：每项目单行）。"""

from solution_writer.db import Database, utc_now

__all__ = ["OutlinesRepo"]


class OutlinesRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def upsert(self, project_id: str, content_md: str, status: str,
               version: int) -> dict:
        """每项目单行（T-9）：存在则覆写 content_md/status/version。"""
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO outlines (project_id, content_md, status, version,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(project_id) DO UPDATE SET content_md = excluded.content_md,"
            " status = excluded.status, version = excluded.version,"
            " updated_at = excluded.updated_at",
            (project_id, content_md, status, version, now, now))
        return self.get(project_id)  # type: ignore[return-value]

    def get(self, project_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM outlines WHERE project_id = ?", (project_id,)).fetchone()
        return dict(row) if row else None

    def set_status_version(self, project_id: str, status: str,
                           version: int) -> dict | None:
        self._db.conn().execute(
            "UPDATE outlines SET status = ?, version = ?, updated_at = ?"
            " WHERE project_id = ?",
            (status, version, utc_now(), project_id))
        return self.get(project_id)
