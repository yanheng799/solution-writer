"""param_items repository——参数清单全部 SQL（docs/m2-design.md §4，D15）。

事务约定（#7）：repo 永不自带事务，由调用方包裹（多语句事务见切片 3 大纲确认）。
"""

from solution_writer.db import Database, new_id, utc_now

__all__ = ["ParamsRepo"]

_UPDATABLE = ("status", "value", "unit", "canonical_name", "note", "original_value")


class ParamsRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def bulk_insert_candidates(self, project_id: str, rows: list[dict]) -> list[str]:
        """批量写入候选（status=candidate）；返回 id 列表（顺序同 rows）。"""
        conn = self._db.conn()
        ids: list[str] = []
        for r in rows:
            item_id = new_id()
            conn.execute(
                "INSERT INTO param_items (id, project_id, canonical_name, unit, value,"
                " kind, occurrences, status, source, citations_json, note,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'candidate', ?, ?, ?, ?, ?)",
                (item_id, project_id, r["canonical_name"], r.get("unit", ""),
                 r["value"], r.get("kind", "item"), r.get("occurrences", 1),
                 r.get("source", "extracted"), r.get("citations_json", "[]"),
                 r.get("note", ""), utc_now(), utc_now()))
            ids.append(item_id)
        return ids

    def create_user_item(self, project_id: str, *, canonical_name: str,
                         value: str, unit: str = "", note: str = "") -> dict:
        """用户新增项（§9.4）：status=modified、source=user、citations=[]，单条原子。"""
        item_id = new_id()
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO param_items (id, project_id, canonical_name, unit, value,"
            " kind, occurrences, status, source, citations_json, note,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, 'item', 1, 'modified', 'user', '[]', ?, ?, ?)",
            (item_id, project_id, canonical_name, unit, value, note, now, now))
        return self.get(item_id)  # type: ignore[return-value]

    def conflict_group_keys(self, project_id: str) -> set[tuple]:
        """冲突组键集（T-10 派生）：同 (canonical_name, unit) 下 DISTINCT value > 1。"""
        rows = self._db.conn().execute(
            "SELECT canonical_name, unit FROM param_items WHERE project_id = ?"
            " GROUP BY canonical_name, unit HAVING COUNT(DISTINCT value) > 1",
            (project_id,)).fetchall()
        return {(r["canonical_name"], r["unit"]) for r in rows}

    def list_by_project(self, project_id: str) -> list[dict]:
        """清单（A2 同名相邻：canonical_name, unit, value 升序）。"""
        rows = self._db.conn().execute(
            "SELECT * FROM param_items WHERE project_id = ?"
            " ORDER BY canonical_name, unit, value",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def counts_by_status(self, project_id: str) -> dict:
        rows = self._db.conn().execute(
            "SELECT status, COUNT(*) AS n FROM param_items WHERE project_id = ?"
            " GROUP BY status", (project_id,)).fetchall()
        counts = {s: 0 for s in ("candidate", "confirmed", "modified", "rejected")}
        for r in rows:
            counts[r["status"]] = r["n"]
        return counts

    def get(self, item_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM param_items WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def update_item(self, item_id: str, **fields) -> dict | None:
        unknown = set(fields) - set(_UPDATABLE)
        if unknown:
            raise ValueError(f"不可更新字段: {sorted(unknown)}")
        if not fields:
            return self.get(item_id)
        assignments = ", ".join(f"{col} = ?" for col in fields)
        self._db.conn().execute(
            f"UPDATE param_items SET {assignments}, updated_at = ? WHERE id = ?",
            (*fields.values(), utc_now(), item_id))
        return self.get(item_id)

    def find_existing_keys(self, project_id: str) -> set[tuple]:
        """全部既有行的 (canonical_name, unit, value) 集合（不分状态）。

        重抽取去重用（§6.3：新候选与既有键相同则跳过；rejected 抑制是其子集）。
        调用方负责事务包裹。
        """
        rows = self._db.conn().execute(
            "SELECT canonical_name, unit, value FROM param_items WHERE project_id = ?",
            (project_id,)).fetchall()
        return {(r["canonical_name"], r["unit"], r["value"]) for r in rows}

    def find_suppressed_keys(self, project_id: str) -> set[tuple]:
        """rejected 行的 (canonical_name, unit, value) 集合（§9.4 抑制后续抽取）。"""
        rows = self._db.conn().execute(
            "SELECT canonical_name, unit, value FROM param_items"
            " WHERE project_id = ? AND status = 'rejected'",
            (project_id,)).fetchall()
        return {(r["canonical_name"], r["unit"], r["value"]) for r in rows}

    def delete_candidates(self, project_id: str) -> int:
        """重抽取前置：删全部 candidate 行（confirmed/modified/rejected 保留，§9.4）。"""
        cur = self._db.conn().execute(
            "DELETE FROM param_items WHERE project_id = ? AND status = 'candidate'",
            (project_id,))
        return cur.rowcount

    def delete_by_project(self, project_id: str) -> int:
        """评测清场（切片 8 裁决 3）：删该项目全部参数行，仅限临时库副本调用。"""
        cur = self._db.conn().execute(
            "DELETE FROM param_items WHERE project_id = ?", (project_id,))
        return cur.rowcount

    def accept_all_candidates(self, project_id: str) -> int:
        """一键全采纳：candidate → confirmed（§9.4）。"""
        cur = self._db.conn().execute(
            "UPDATE param_items SET status = 'confirmed', updated_at = ?"
            " WHERE project_id = ? AND status = 'candidate'",
            (utc_now(), project_id))
        return cur.rowcount
