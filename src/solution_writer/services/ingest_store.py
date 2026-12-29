"""解析产物入库——chunks + images 单事务写入（docs/m1-design.md §7.3）。

裁决 1：threading.local 连接 + asyncio.to_thread 意味着跨 to_thread 调用可能
换线程换连接——事务必须整体放进一个同步函数里经一次 to_thread 执行。
"""

from solution_writer.db import Database
from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.images import ImageRepo

__all__ = ["store_chunks_and_images"]


def store_chunks_and_images(db: Database, project_id: str, file_id: str,
                            chunks: list[dict], images_rows: list[dict]) -> None:
    """单事务写入 chunks（返回 rowid 映射）与 images（chunk_id 归属）；异常回滚。"""
    conn = db.conn()
    conn.execute("BEGIN")
    try:
        rowids = ChunkRepo(db).bulk_insert(project_id, file_id, chunks)
        ImageRepo(db).bulk_create(project_id, file_id, images_rows, rowids)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
