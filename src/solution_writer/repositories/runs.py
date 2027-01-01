"""writing_runs repository——运行审计与在途判定（docs/m2-design.md §4/§5.5）。

只作审计与在途判定，不驱动状态机（§5.5 逐字）。
"""

import json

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

    def try_create(self, project_id: str, kind: str, chapter_id: str | None = None,
                   meta_json: str = "{}") -> dict | None:
        """单事务「查在途 + 创建」（§5.5 拒绝而非排队的 TOCTOU 收口，审查修复 I3）。

        已有同项目 running run → 返回 None（端点转 409 params_busy）。
        """
        conn = self._db.conn()
        conn.execute("BEGIN")
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM writing_runs WHERE project_id = ?"
                " AND status = 'running' AND kind != 'experience'",
                (project_id,)).fetchone()[0]
            if n:
                conn.execute("ROLLBACK")
                return None
            run_id = new_id()
            now = utc_now()
            conn.execute(
                "INSERT INTO writing_runs (id, project_id, chapter_id, kind, status,"
                " model, meta_json, started_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'running', '', ?, ?, ?)",
                (run_id, project_id, chapter_id, kind, meta_json, now, now))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return self.get(run_id)

    def set_model(self, run_id: str, model: str) -> None:
        """审计：记录本次 run 实际使用的模型名（§8.2 writing_runs.model）。"""
        self._db.conn().execute(
            "UPDATE writing_runs SET model = ?, updated_at = ? WHERE id = ?",
            (model, utc_now(), run_id))

    def latest_succeeded_meta(self, project_id: str, kind: str) -> dict | None:
        """最近一次成功 run 的 meta_json（§6.3 truncated 口径=本次抽取，审查修复 I8）。"""
        row = self._db.conn().execute(
            "SELECT meta_json FROM writing_runs WHERE project_id = ? AND kind = ?"
            " AND status = 'succeeded' ORDER BY started_at DESC, rowid DESC LIMIT 1",
            (project_id, kind)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["meta_json"])
        except ValueError:
            return None

    def get(self, run_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def find_running(self, project_id: str) -> list[dict]:
        """在途门禁视角：经验提炼为轻任务不计入（切片 6 裁决 1，§11.7 异步不阻断）。"""
        rows = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE project_id = ? AND status = 'running'"
            " AND kind != 'experience'", (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def latest_succeeded_for_chapter(self, project_id: str,
                                     chapter_id: str) -> dict | None:
        """本章最近一次成功 chapter run（§12.1 rewrite 分流读 meta）。"""
        row = self._db.conn().execute(
            "SELECT * FROM writing_runs WHERE project_id = ? AND chapter_id = ?"
            " AND kind = 'chapter' AND status = 'succeeded'"
            " ORDER BY started_at DESC, rowid DESC LIMIT 1",
            (project_id, chapter_id)).fetchone()
        return dict(row) if row else None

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
