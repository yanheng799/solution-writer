"""chunks repository——chunks 表与 FTS 索引的全部 SQL（D15）。

chunks_fts 为外部内容表（content='chunks'），经触发器同步，本层只写 chunks 表。
"""

from solution_writer.db import Database


class ChunkRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def bulk_insert(self, project_id: str, source_file_id: str,
                    chunks: list[dict]) -> dict[int, int]:
        """单事务批量写入切块（rows: chunk_index/heading_path/text + 可选页码与字符区间）。

        返回 {chunk_index: rowid} 映射——rowid 即 chunks.id（FTS 外部内容锚点，
        T-3），images.chunk_id 归属依赖它。逐条 INSERT 以收集 lastrowid。
        事务感知：调用方已开事务（store_chunks_and_images 单事务包裹）时沿用，
        不再嵌套 BEGIN/COMMIT。
        """
        conn = self._db.conn()
        own_tx = not conn.in_transaction
        if own_tx:
            conn.execute("BEGIN")
        mapping: dict[int, int] = {}
        try:
            for c in chunks:
                cur = conn.execute(
                    "INSERT INTO chunks (project_id, source_file_id, chunk_index, heading_path,"
                    " page_numbers, char_start, char_end, text)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        project_id,
                        source_file_id,
                        c["chunk_index"],
                        c.get("heading_path", ""),
                        c.get("page_numbers", ""),
                        c.get("char_start", 0),
                        c.get("char_end", 0),
                        c["text"],
                    ),
                )
                mapping[c["chunk_index"]] = cur.lastrowid
            if own_tx:
                conn.execute("COMMIT")
        except BaseException:
            if own_tx:
                conn.execute("ROLLBACK")
            raise
        return mapping

    def delete_by_file(self, source_file_id: str) -> None:
        self._db.conn().execute(
            "DELETE FROM chunks WHERE source_file_id = ?", (source_file_id,)
        )
