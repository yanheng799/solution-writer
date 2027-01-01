"""chapters / chapter_reviews / chapter_rollups repository（docs/m2-design.md §4）。

事务约定（#7）：repo 永不自带事务（大纲确认的多语句事务在切片 3 由调用方包裹）。
"""

from solution_writer.db import Database, new_id, utc_now

__all__ = ["ChaptersRepo", "RollupsRepo"]

_CHAPTER_UPDATABLE = ("status", "content_md", "summary", "summary_source_hash",
                      "review_issues_json", "stale_reasons_json", "truncated",
                      "error_code", "error_message", "order_index", "level",
                      "outline_note", "title", "target_chars")

_LIST_COLUMNS = ("id", "project_id", "order_index", "title", "level", "status",
                 "summary", "summary_source_hash", "review_issues_json",
                 "stale_reasons_json", "truncated", "target_chars",
                 "created_at", "updated_at")

#: 大纲目录投影（§11.2：目录需要 outline_note；列表契约不含该列，故单独投影）
_TOC_COLUMNS = ("id", "order_index", "title", "level", "outline_note")


class ChaptersRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def bulk_create(self, project_id: str, rows: list[dict]) -> list[str]:
        """批量建章（大纲确认解析产出：order_index/title/level/outline_note）。"""
        ids: list[str] = []
        now = utc_now()
        for r in rows:
            cid = new_id()
            self._db.conn().execute(
                "INSERT INTO chapters (id, project_id, order_index, title, level,"
                " outline_note, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, project_id, r["order_index"], r["title"], r["level"],
                 r.get("outline_note", ""), now, now))
            ids.append(cid)
        return ids

    def get(self, chapter_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM chapters WHERE id = ?", (chapter_id,)).fetchone()
        return dict(row) if row else None

    def list_by_project(self, project_id: str) -> list[dict]:
        """章节列表（§6.3 契约：不含正文 content_md）。"""
        cols = ", ".join(_LIST_COLUMNS)
        rows = self._db.conn().execute(
            f"SELECT {cols} FROM chapters WHERE project_id = ?"
            " ORDER BY order_index",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_full(self, project_id: str) -> list[dict]:
        """全列投影（M2-5：API 派生 summary_stale/word_count 需要 content_md）。"""
        rows = self._db.conn().execute(
            "SELECT * FROM chapters WHERE project_id = ? ORDER BY order_index",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def counts(self, project_id: str) -> dict:
        """SSE connected.project.counts（§7）。"""
        row = self._db.conn().execute(
            "SELECT COUNT(*) AS total,"
            " SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END) AS confirmed"
            " FROM chapters WHERE project_id = ?", (project_id,)).fetchone()
        return {"chapters_total": row["total"],
                "chapters_confirmed": row["confirmed"] or 0}

    def list_toc(self, project_id: str) -> list[dict]:
        """大纲目录投影（§11.2：含 outline_note，供上下文装配构造目录）。

        `list_by_project` 按 §6.3 契约不含 outline_note（审查发现 1：目录因此
        退化为纯标题），故目录单独走本投影。
        """
        cols = ", ".join(_TOC_COLUMNS)
        rows = self._db.conn().execute(
            f"SELECT {cols} FROM chapters WHERE project_id = ?"
            " ORDER BY order_index",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def list_by_status_all(self, status: str) -> list[dict]:
        """全库按状态扫描（启动恢复用，docs/m2-design.md §5.5）。"""
        cols = ", ".join(_LIST_COLUMNS) + ", content_md"
        rows = self._db.conn().execute(
            f"SELECT {cols} FROM chapters WHERE status = ? ORDER BY order_index",
            (status,)).fetchall()
        return [dict(r) for r in rows]

    def list_by_status(self, project_id: str, status: str) -> list[dict]:
        cols = ", ".join(_LIST_COLUMNS)
        rows = self._db.conn().execute(
            f"SELECT {cols} FROM chapters WHERE project_id = ? AND status = ?"
            " ORDER BY order_index",
            (project_id, status)).fetchall()
        return [dict(r) for r in rows]

    def update(self, chapter_id: str, **fields) -> dict | None:
        unknown = set(fields) - set(_CHAPTER_UPDATABLE)
        if unknown:
            raise ValueError(f"不可更新字段: {sorted(unknown)}")
        if not fields:
            return self.get(chapter_id)
        assignments = ", ".join(f"{col} = ?" for col in fields)
        self._db.conn().execute(
            f"UPDATE chapters SET {assignments}, updated_at = ? WHERE id = ?",
            (*fields.values(), utc_now(), chapter_id))
        return self.get(chapter_id)

    def delete(self, chapter_id: str) -> None:
        self._db.conn().execute("DELETE FROM chapters WHERE id = ?", (chapter_id,))

    def shift_order_indexes(self, project_id: str, delta: int) -> None:
        """全部章 order_index 偏移（§10.3 步骤 3：先 -1000 再赋新值规避 UNIQUE）。"""
        self._db.conn().execute(
            "UPDATE chapters SET order_index = order_index + ? WHERE project_id = ?",
            (delta, project_id))

    # ---- chapter_reviews（A8/T-11）----

    def add_review(self, chapter_id: str, round: int, issues_json: str,
                   revised_md: str, applied: int = 0) -> dict:
        row_id = new_id()
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO chapter_reviews (id, chapter_id, round, issues_json,"
            " revised_md, applied, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row_id, chapter_id, round, issues_json, revised_md, applied, now))
        return {"id": row_id, "chapter_id": chapter_id, "round": round,
                "issues_json": issues_json, "revised_md": revised_md,
                "applied": applied, "created_at": now}

    def list_reviews(self, chapter_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM chapter_reviews WHERE chapter_id = ? ORDER BY round",
            (chapter_id,)).fetchall()
        return [dict(r) for r in rows]

    def mark_review_applied(self, review_id: str) -> None:
        """该轮评审之后执行了重写（§11.1：applied=1）。"""
        self._db.conn().execute(
            "UPDATE chapter_reviews SET applied = 1 WHERE id = ?", (review_id,))

    def delete_reviews(self, chapter_id: str) -> None:
        self._db.conn().execute(
            "DELETE FROM chapter_reviews WHERE chapter_id = ?", (chapter_id,))


class RollupsRepo:
    """前序摘要压缩缓存（A7/T-12：主键 (project_id, upto_order_index)）。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, project_id: str, upto_order_index: int) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM chapter_rollups WHERE project_id = ? AND upto_order_index = ?",
            (project_id, upto_order_index)).fetchone()
        return dict(row) if row else None

    def put(self, project_id: str, upto_order_index: int, content: str,
            source_chapter_ids: list[str]) -> dict:
        now = utc_now()
        self._db.conn().execute(
            "INSERT INTO chapter_rollups (project_id, upto_order_index, content,"
            " source_chapter_ids, created_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(project_id, upto_order_index) DO UPDATE SET"
            " content = excluded.content, source_chapter_ids = excluded.source_chapter_ids,"
            " created_at = excluded.created_at",
            (project_id, upto_order_index, content,
             __import__("json").dumps(source_chapter_ids), now))
        return self.get(project_id, upto_order_index)  # type: ignore[return-value]

    def invalidate_from(self, project_id: str, order_index: int) -> int:
        """某章摘要重算 → 删除 upto >= 该章 order_index 的缓存（A7/T-12 失效条件）。"""
        cur = self._db.conn().execute(
            "DELETE FROM chapter_rollups WHERE project_id = ? AND upto_order_index >= ?",
            (project_id, order_index))
        return cur.rowcount

    def delete_all(self, project_id: str) -> int:
        """大纲结构变化（增删/重排）→ 清空该项目全部 rollup（§11.4）。"""
        cur = self._db.conn().execute(
            "DELETE FROM chapter_rollups WHERE project_id = ?", (project_id,))
        return cur.rowcount
