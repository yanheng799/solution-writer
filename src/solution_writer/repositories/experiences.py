"""experiences repository——经验条目（docs/m2-design.md §4/T-8：INTEGER PK + FTS 锚点）。

召回查询（§12.4 FTS+LIKE+限流）在切片 6 加入；本切片交付基础读写。
"""

from solution_writer.db import Database, utc_now

__all__ = ["ExperiencesRepo"]


class ExperiencesRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def insert(self, *, scope: str, category: str, content: str, source: str,
               project_id: str | None = None,
               source_chapter_id: str | None = None) -> dict:
        """id 为 INTEGER PRIMARY KEY 自增（T-8，FTS 外部内容锚点）——不传 id。"""
        now = utc_now()
        cur = self._db.conn().execute(
            "INSERT INTO experiences (project_id, scope, category, content, source,"
            " source_chapter_id, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (project_id, scope, category, content, source, source_chapter_id,
             now, now))
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def get(self, experience_id: int) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM experiences WHERE id = ?", (experience_id,)).fetchone()
        return dict(row) if row else None

    def list_by_project(self, project_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM experiences WHERE project_id = ? ORDER BY updated_at DESC",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_global(self, limit: int = 20, category: str | None = None) -> list[dict]:
        if category:
            rows = self._db.conn().execute(
                "SELECT * FROM experiences WHERE scope = 'global' AND category = ?"
                " ORDER BY adopt_count DESC, updated_at DESC LIMIT ?",
                (category, limit)).fetchall()
        else:
            rows = self._db.conn().execute(
                "SELECT * FROM experiences WHERE scope = 'global'"
                " ORDER BY adopt_count DESC, updated_at DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]
