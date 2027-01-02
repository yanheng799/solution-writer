"""calc_items / calc_runs repository（M4 计算书）。

事务约定同 M2：repo 不自带事务，多语句由调用方包裹。
"""

import json
from typing import Any

from solution_writer.db import Database, new_id, utc_now

__all__ = ["CalcRepo"]


class CalcRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------------- calc_items ----------------

    def list_items(self, project_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM calc_items WHERE project_id = ? ORDER BY order_index",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_item(self, item_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM calc_items WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def item_by_algorithm(self, project_id: str, algorithm_key: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM calc_items WHERE project_id = ? AND algorithm_key = ?",
            (project_id, algorithm_key)).fetchone()
        return dict(row) if row else None

    def create_item(self, project_id: str, *, algorithm_key: str, title: str,
                    order_index: int, inputs: dict[str, float] | None = None,
                    note: str = "") -> dict:
        item_id = new_id()
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO calc_items (id, project_id, algorithm_key, title, order_index,"
            " inputs_json, status, note, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (item_id, project_id, algorithm_key, title, order_index,
             json.dumps(inputs or {}, ensure_ascii=False), note, now, now))
        return self.get_item(item_id)  # type: ignore[return-value]

    def update_item(self, item_id: str, **fields: Any) -> dict | None:
        allowed = {"title", "order_index", "inputs_json", "status", "latest_run_id", "note"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"不可更新字段: {sorted(unknown)}")
        if not fields:
            return self.get_item(item_id)
        assignments = ", ".join(f"{col} = ?" for col in fields)
        self._db.conn().execute(
            f"UPDATE calc_items SET {assignments}, updated_at = ? WHERE id = ?",
            (*fields.values(), utc_now(), item_id))
        return self.get_item(item_id)

    def set_inputs(self, item_id: str, inputs: dict) -> dict | None:
        return self.update_item(item_id, inputs_json=json.dumps(inputs, ensure_ascii=False))

    def delete_items(self, project_id: str) -> int:
        cur = self._db.conn().execute(
            "DELETE FROM calc_items WHERE project_id = ?", (project_id,))
        return cur.rowcount

    # ---------------- calc_runs ----------------

    def next_version(self, item_id: str) -> int:
        row = self._db.conn().execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM calc_runs WHERE item_id = ?",
            (item_id,)).fetchone()
        return int(row["v"]) + 1

    def add_run(self, item_id: str, project_id: str, *, value: float, unit: str,
                substituted: str, latex: str, latex_symbolic: str,
                inputs: dict[str, float], checks: list[dict], passed: bool,
                engine: str = "ast@1") -> dict:
        run_id = new_id()
        self._db.conn().execute(
            "INSERT INTO calc_runs (id, item_id, project_id, version, inputs_json, value,"
            " unit, substituted, latex, latex_symbolic, checks_json, passed, engine,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, item_id, project_id, self.next_version(item_id),
             json.dumps(inputs, ensure_ascii=False), value, unit, substituted, latex,
             latex_symbolic, json.dumps(checks, ensure_ascii=False),
             1 if passed else 0, engine, utc_now()))
        row = self._db.conn().execute(
            "SELECT * FROM calc_runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row)

    def latest_run(self, item_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM calc_runs WHERE item_id = ? ORDER BY version DESC LIMIT 1",
            (item_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(self, item_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM calc_runs WHERE item_id = ? ORDER BY version DESC",
            (item_id,)).fetchall()
        return [dict(r) for r in rows]
