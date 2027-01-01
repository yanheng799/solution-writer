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
        事务约定（#7）：repo 永不自带事务，由调用方包裹（store_chunks_and_images
        是唯一事务点；直测/独立调用方自行 BEGIN/COMMIT）。
        """
        conn = self._db.conn()
        mapping: dict[int, int] = {}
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
        return mapping

    def delete_by_file(self, source_file_id: str) -> None:
        self._db.conn().execute(
            "DELETE FROM chunks WHERE source_file_id = ?", (source_file_id,)
        )

    # ------------------------------------------------- 检索分流（§9.1）

    def find_by_offset(self, project_id: str, source_file_id: str,
                       offset: int) -> dict | None:
        """按文件内字符偏移反查块（M2 locate_chunk，§9.1）。

        char_start/char_end 是每文件内偏移——必须按 source_file_id 过滤
        （审查修复 I4：项目级反查在多文件项目会命中错误文件的块）。
        """
        row = self._db.conn().execute(
            "SELECT * FROM chunks WHERE project_id = ? AND source_file_id = ?"
            " AND char_start <= ? AND char_end > ?"
            " ORDER BY char_start DESC LIMIT 1",
            (project_id, source_file_id, offset, offset)).fetchone()
        return dict(row) if row else None

    def search(self, project_id: str, query: str, top_k: int = 5,
               category: str | None = None) -> list[dict]:
        r"""查询分流：词条 ≥3 字符进 FTS MATCH（bm25 升序，score=-bm25）；<3 字符
        LIKE 回退查原文列；混合取交集（AND 语义）；全短词纯 LIKE 按 chunk_index。

        返回 hit 行（含 source_file_id/category/original_filename/heading_path/
        chunk_index/page_numbers/text/score）。MATCH 词双引号包裹防 FTS5 语法注入
        ；LIKE 词转义 %/_/\ 后按字面匹配。
        """
        long_terms = [w for w in query.split() if len(w) >= 3]
        short_terms = [w for w in query.split() if 0 < len(w) < 3]
        if not long_terms and not short_terms:
            return []

        cat_sql, cat_params = ("AND sf.category = ?", [category]) if category else ("", [])
        base_from = ("FROM chunks c JOIN source_files sf ON sf.id = c.source_file_id"
                     " WHERE c.project_id = ?")
        base_params = [project_id]

        def _run_match(limit: int | None) -> list[dict]:
            # FTS5 字符串内 "" 是转义引号——词条内嵌 " 翻倍后按字面匹配（审查修复 C1）
            match_expr = " ".join(f'"{w.replace(chr(34), chr(34) * 2)}"' for w in long_terms)
            sql = (f"SELECT c.*, sf.category, sf.original_filename,"
                   f" bm25(chunks_fts) AS rank, -bm25(chunks_fts) AS score"
                   f" FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
                   f" JOIN source_files sf ON sf.id = c.source_file_id"
                   f" WHERE chunks_fts MATCH ? AND c.project_id = ? {cat_sql}"
                   f" ORDER BY rank")
            params = [match_expr, project_id, *cat_params]
            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)
            return [dict(r) for r in self._db.conn().execute(sql, params).fetchall()]
            return [dict(r) for r in self._db.conn().execute(sql, params).fetchall()]

        def _run_like(term: str) -> set[int]:
            escaped = term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
            sql = (f"SELECT c.id {base_from} AND c.text LIKE '%' || ? || '%' ESCAPE '\\'"
                   f" {cat_sql}")
            params = [*base_params, escaped, *cat_params]
            return {r["id"] for r in self._db.conn().execute(sql, params).fetchall()}

        if long_terms:
            # 有短词时 MATCH 不截断（审查修复 I1）：交集后再取 top_k，防窗口外命中被吞
            hits = _run_match(None if short_terms else top_k)
            for term in short_terms:                 # 混合查询：∩ 各短词 LIKE 结果
                like_ids = _run_like(term)
                hits = [h for h in hits if h["id"] in like_ids]
            return hits[:top_k]

        # 全短词：纯 LIKE（第一个词进主 SQL），按 chunk_index 排序（无 bm25）；
        # LIMIT 在全部交集之后（审查修复 I1）
        escaped_first = short_terms[0].replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        sql = (f"SELECT c.*, sf.category, sf.original_filename, NULL AS score"
               f" {base_from} AND c.text LIKE '%' || ? || '%' ESCAPE '\\'"
               f" {cat_sql}"
               f" ORDER BY c.chunk_index")
        params = [*base_params, escaped_first, *cat_params]
        rows = self._db.conn().execute(sql, params).fetchall()
        results = [dict(r) for r in rows]
        for term in short_terms[1:]:                 # 多短词：逐词 LIKE 取交集
            keep = _run_like(term)
            results = [h for h in results if h["id"] in keep]
        return results[:top_k]
