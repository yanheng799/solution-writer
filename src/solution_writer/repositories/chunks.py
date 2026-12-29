"""chunks repository——chunks 表与 FTS 索引的全部 SQL（D15）。

chunks_fts 为外部内容表（content='chunks'），经触发器同步，本层只写 chunks 表。
"""

from solution_writer.db import Database


class ChunkRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def bulk_insert(self, project_id: str, source_file_id: str, chunks: list[dict]) -> None:
        """单事务批量写入切块（rows: chunk_index/heading_path/text + 可选页码与字符区间）。"""
        conn = self._db.conn()
        conn.execute("BEGIN")
        try:
            conn.executemany(
                "INSERT INTO chunks (project_id, source_file_id, chunk_index, heading_path,"
                " page_numbers, char_start, char_end, text)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        project_id,
                        source_file_id,
                        c["chunk_index"],
                        c.get("heading_path", ""),
                        c.get("page_numbers", ""),
                        c.get("char_start", 0),
                        c.get("char_end", 0),
                        c["text"],
                    )
                    for c in chunks
                ],
            )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

    def delete_by_file(self, source_file_id: str) -> None:
        self._db.conn().execute(
            "DELETE FROM chunks WHERE source_file_id = ?", (source_file_id,)
        )
