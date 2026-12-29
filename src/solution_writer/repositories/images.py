"""images repository——images 表的全部 SQL（D15）。"""

from solution_writer.db import Database, new_id, utc_now


class ImageRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        image_id: str,
        project_id: str,
        source_file_id: str,
        stored_path: str,
        zip_entry_name: str,
        markdown_ref: str | None = None,
        width: int | None = None,
        height: int | None = None,
        page_no: int | None = None,
        chunk_id: int | None = None,
        source: str = "parsed",
    ) -> dict:
        self._db.conn().execute(
            "INSERT INTO images (id, project_id, source_file_id, stored_path,"
            " zip_entry_name, markdown_ref, width, height, page_no, chunk_id, source,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (image_id, project_id, source_file_id, stored_path, zip_entry_name,
             markdown_ref, width, height, page_no, chunk_id, source, utc_now()),
        )
        return self.get(image_id)  # type: ignore[return-value]

    def get(self, image_id: str) -> dict | None:
        row = self._db.conn().execute(
            "SELECT * FROM images WHERE id = ?", (image_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_by_project(self, project_id: str) -> list[dict]:
        rows = self._db.conn().execute(
            "SELECT * FROM images WHERE project_id = ? ORDER BY created_at",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def next_id(self) -> str:
        return new_id()

    def bulk_create(self, project_id: str, source_file_id: str, rows: list[dict],
                    chunk_rowids: dict[int, int]) -> None:
        """批量写入 images（无事务——由调用方的单事务包裹，§7.3）。

        rows 键：zip_entry_name/stored_path/markdown_ref/chunk_index/page_no；
        chunk_index 经 chunk_rowids 映射为 chunks.id，未归属（None/缺映射）置 NULL。
        """
        conn = self._db.conn()
        now = utc_now()
        conn.executemany(
            "INSERT INTO images (id, project_id, source_file_id, stored_path,"
            " zip_entry_name, markdown_ref, width, height, page_no, chunk_id, source,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (new_id(), project_id, source_file_id, r["stored_path"],
                 r["zip_entry_name"], r.get("markdown_ref"), r.get("width"),
                 r.get("height"), r.get("page_no"),
                 chunk_rowids.get(r["chunk_index"]) if r.get("chunk_index") is not None else None,
                 "parsed", now)
                for r in rows
            ],
        )

    def list_by_chunk_ids(self, chunk_ids: list[int]) -> dict[int, list[dict]]:
        """按切块 id 集合取关联图片元数据（检索命中附带，裁决 3.2）。"""
        if not chunk_ids:
            return {}
        placeholders = ",".join("?" for _ in chunk_ids)
        rows = self._db.conn().execute(
            f"SELECT * FROM images WHERE chunk_id IN ({placeholders})", chunk_ids
        ).fetchall()
        out: dict[int, list[dict]] = {}
        for r in rows:
            d = dict(r)
            out.setdefault(d["chunk_id"], []).append({
                "id": d["id"], "zip_entry_name": d["zip_entry_name"],
                "width": d["width"], "height": d["height"],
            })
        return out

    def delete_by_file(self, source_file_id: str) -> None:
        self._db.conn().execute(
            "DELETE FROM images WHERE source_file_id = ?", (source_file_id,)
        )
