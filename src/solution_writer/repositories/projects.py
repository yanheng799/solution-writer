"""projects repository——projects 表的全部 SQL（D15）。"""

from solution_writer.db import Database, new_id, utc_now


class ProjectRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, name: str) -> dict:
        pid = new_id()
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO projects (id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (pid, name, now, now),
        )
        return self.get(pid)  # type: ignore[return-value]

    def get(self, project_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        return dict(row) if row else None

    def list(self) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM projects ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def update(self, project_id: str, name: str) -> dict | None:
        self._db.conn().execute(
            "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
            (name, utc_now(), project_id),
        )
        return self.get(project_id)

    def delete(self, project_id: str) -> None:
        self._db.conn().execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def file_stats(self, project_id: str) -> dict:
        rows = self._db.conn().execute(
            "SELECT parse_status, COUNT(*) AS n FROM source_files"
            " WHERE project_id = ? GROUP BY parse_status",
            (project_id,),
        ).fetchall()
        return {
            "total": sum(r["n"] for r in rows),
            "by_parse_status": {r["parse_status"]: r["n"] for r in rows},
        }

    # ---- M2：项目阶段（docs/m2-design.md §5.1）----

    def get_stage(self, project_id: str) -> str:
        row = self._db.conn().execute(
            "SELECT stage FROM projects WHERE id = ?", (project_id,)).fetchone()
        return row["stage"] if row else "materials"

    def set_stage(self, project_id: str, stage: str) -> dict | None:
        self._db.conn().execute(
            "UPDATE projects SET stage = ? WHERE id = ?", (stage, project_id))
        return self.get(project_id)
