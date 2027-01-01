"""experiences repository——经验条目（docs/m2-design.md §4/T-8：INTEGER PK + FTS 锚点）。

召回（§12.4）：FTS trigram MATCH → 无命中 LIKE 回退；项目优先、同级
adopt_count/updated_at 降序；项目级命中 <3 条才用全局补足（source 白名单）。
"""

from solution_writer.db import Database, utc_now

__all__ = ["ExperiencesRepo"]

_GLOBAL_SOURCES = ("template", "exemplar", "review")
_ORDER = " ORDER BY adopt_count DESC, updated_at DESC"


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

    def bump_adopt(self, experience_id: int) -> None:
        """归一化去重命中（§12.3）：adopt_count+1、updated_at 刷新。"""
        self._db.conn().execute(
            "UPDATE experiences SET adopt_count = adopt_count + 1, updated_at = ?"
            " WHERE id = ?", (utc_now(), experience_id))

    def merge_into(self, experience_id: int, content: str, add_count: int) -> None:
        """批量合并落地（§12.3）：保留原 id、更新 content、adopt_count 相加。"""
        self._db.conn().execute(
            "UPDATE experiences SET content = ?, adopt_count = adopt_count + ?,"
            " updated_at = ? WHERE id = ?",
            (content, add_count, utc_now(), experience_id))

    def list_for_dedup(self, project_id: str) -> list[dict]:
        """去重候选（§12.3）：同项目条目 + 全部全局条目。"""
        rows = self._db.conn().execute(
            "SELECT * FROM experiences WHERE project_id = ? OR scope = 'global'",
            (project_id,)).fetchall()
        return [dict(r) for r in rows]

    def _search(self, where: str, params: list, words: list[str]) -> list[dict]:
        conn = self._db.conn()
        if not words:
            rows = conn.execute(f"SELECT * FROM experiences WHERE {where}{_ORDER}",
                                params).fetchall()
            return [dict(r) for r in rows]
        match = " OR ".join('"' + w.replace('"', '""') + '"' for w in words)
        rows = conn.execute(
            f"SELECT * FROM experiences WHERE {where}"
            " AND id IN (SELECT rowid FROM experiences_fts WHERE experiences_fts MATCH ?)"
            + _ORDER, [*params, match]).fetchall()
        if rows:
            return [dict(r) for r in rows]
        like = " OR ".join("content LIKE ?" for _ in words)      # FTS 无命中回退
        rows = conn.execute(
            f"SELECT * FROM experiences WHERE {where} AND ({like}){_ORDER}",
            [*params, *(f"%{w}%" for w in words)]).fetchall()
        return [dict(r) for r in rows]

    def recall(self, project_id: str, categories: list[str], words: list[str],
               limit: int = 5) -> list[dict]:
        """§12.4 召回：项目优先；项目级命中 <3 条才用全局补足到 limit；
        全局侧再校验 source 白名单（入库侧之外的第二道）。"""
        ph = ",".join("?" for _ in categories)
        project = self._search(
            f"project_id = ? AND category IN ({ph})",
            [project_id, *categories], words)[:limit]
        if len(project) >= 3:
            return project
        gph = ",".join("?" for _ in _GLOBAL_SOURCES)
        glob = self._search(
            f"scope = 'global' AND category IN ({ph}) AND source IN ({gph})",
            [*categories, *_GLOBAL_SOURCES], words)
        return (project + glob)[:limit]
