"""writing_runs repository——运行审计与在途判定（docs/m2-design.md §4/§5.5）。

只作审计与在途判定，不驱动状态机（§5.5 逐字）。
"""

from solution_writer.db import Database, new_id, utc_now

__all__ = ["RunsRepo"]


class RunsRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, project_id: str, kind: str, chapter_id: str | None = None,
               model: str = "", meta_json: str = "{}") -> dict:
        run_id = new_id()
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO writing_runs (id, project_id, chapter_id, kind, status,"
            " model, meta_json, started_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'running', ?, ?, ?, ?)",
            (run_id, project_id, chapter_id, kind, model, meta_json, now, now))
        return self.get(run_id)  # type: ignore[return-value]

    def get(self, run_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def find_running(self, project_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE project_id = ? AND status = 'running'",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def mark_finished(self, run_id: str, status: str, error_code: str | None = None,
                      error_message: str | None = None,
                      meta_json: str | None = None) -> dict | None:
        assignments = ["status = ?", "error_code = ?", "error_message = ?",
                       "finished_at = ?", "updated_at = ?"]
        params: list = [status, error_code, error_message, utc_now(), utc_now()]
        if meta_json is not None:
            assignments.append("meta_json = ?")
            params.append(meta_json)
        params.append(run_id)
        self._db.conn().execute(
            f"UPDATE writing_runs SET {', '.join(assignments)} WHERE id = ?", params)
        return self.get(run_id)

    def list_running(self) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE status = 'running'").fetchall()
        return [dict(r) for r in rows]
