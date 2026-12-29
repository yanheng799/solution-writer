-- 000_init.sql — M1 全量表结构（docs/m1-design.md §7.2，已验证 DDL）
-- 注意：连接级 PRAGMA（WAL/busy_timeout/foreign_keys）由 db.py 在事务外设置，不写入迁移文件。

CREATE TABLE projects (
    id          TEXT PRIMARY KEY,                    -- uuid4 hex
    name        TEXT NOT NULL,                       -- 写作目标，如「特高压组塔方案」（D24：无需求实体）
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE source_files (
    id                  TEXT PRIMARY KEY,            -- uuid4 hex
    project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    category            TEXT NOT NULL CHECK (category IN
                          ('project_material', 'template', 'exemplar')),
    original_filename   TEXT NOT NULL,
    stored_path         TEXT NOT NULL,               -- data/projects/{pid}/files/{fid}/<filename>
    file_size           INTEGER NOT NULL,
    mime_type           TEXT NOT NULL,
    parse_status        TEXT NOT NULL DEFAULT 'pending'
                        CHECK (parse_status IN ('pending', 'uploaded', 'submitted',
                                                'parsing', 'completed', 'failed')),
    parse_error_code    TEXT,            -- 非 failed 为 NULL（错误码见设计 §10.4）
    parse_error_message TEXT,            -- 含 Provider err_msg / trace_id
    mineru_batch_id     TEXT,            -- 申请上传链接成功即落库（恢复轮询依赖）
    mineru_task_id      TEXT,
    full_zip_url        TEXT,            -- done 后可下载的结果包地址
    markdown_path       TEXT,            -- data/.../parsed/full.md；completed 非空
    middle_json_path    TEXT,            -- data/.../parsed/middle.json；可缺失（degraded）
    model_version       TEXT NOT NULL DEFAULT 'vlm',
    parse_started_at    TEXT,
    parse_finished_at   TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX idx_source_files_project ON source_files(project_id, created_at);

-- 检索切块（FTS5 外部内容表；chunk_id 即本表 rowid）
CREATE TABLE chunks (
    id             INTEGER PRIMARY KEY,
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_file_id TEXT NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
    chunk_index    INTEGER NOT NULL,                 -- 文件内 0 起序号
    heading_path   TEXT NOT NULL DEFAULT '',         -- '2.1 网络架构 > 2.1.2 拓扑'
    page_numbers   TEXT NOT NULL DEFAULT '',         -- '3,4'；middle.json 缺失时为 ''
    char_start     INTEGER NOT NULL DEFAULT 0,       -- 在 full.md 中的字符区间（调试/对齐用）
    char_end       INTEGER NOT NULL DEFAULT 0,
    text           TEXT NOT NULL,                    -- 切块正文（原文，展示用）
    UNIQUE (source_file_id, chunk_index)
);
CREATE INDEX idx_chunks_project ON chunks(project_id);
-- source_file_id 前缀查询已由 UNIQUE (source_file_id, chunk_index) 覆盖，不单建索引

CREATE VIRTUAL TABLE chunks_fts USING fts5(
    text,                                          -- trigram 模式读 chunks.text
    content = 'chunks',
    content_rowid = 'id',
    tokenize = 'trigram'
);

CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE images (
    id              TEXT PRIMARY KEY,                -- uuid4 hex
    project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_file_id  TEXT NOT NULL REFERENCES source_files(id) ON DELETE CASCADE,
    stored_path     TEXT NOT NULL,                   -- data/.../parsed/images/abc.jpg
    zip_entry_name  TEXT NOT NULL,                   -- zip 内相对路径（与 markdown 引用对照）
    markdown_ref    TEXT,                            -- full.md 中出现的引用串（尽力填充）
    width           INTEGER,
    height          INTEGER,
    page_no         INTEGER,
    chunk_id        INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
                    -- 归属切块（D25：检索命中返回关联图片；章节归组由切块 heading_path 派生）
                    -- 未被任何 markdown 引用的图片为 NULL
    source          TEXT NOT NULL DEFAULT 'parsed'
                    CHECK (source IN ('parsed', 'user_upload')),   -- D25：M3 手动上传替换预留
    created_at      TEXT NOT NULL
);
CREATE INDEX idx_images_project ON images(project_id);
CREATE INDEX idx_images_file ON images(source_file_id);

CREATE TABLE app_meta (                            -- 运行期键值：FTS 分词器记录（设计 §9.3）等
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
