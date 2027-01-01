-- 001_m2.sql — M2 写作主流程表结构（docs/m2-design.md §8.2，已验证 DDL）

-- T-7：项目阶段（§5.1）
ALTER TABLE projects ADD COLUMN stage TEXT NOT NULL DEFAULT 'materials'
    CHECK (stage IN ('materials', 'params_pending', 'outline_pending', 'writing', 'completed'));

-- 参数清单（A2/A3/§9）
CREATE TABLE param_items (
    id             TEXT PRIMARY KEY,                -- uuid4 hex
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    canonical_name TEXT NOT NULL,                   -- 规范名（分组键 1）
    unit           TEXT NOT NULL DEFAULT '',        -- 单位（分组键 2）；无单位 ''
    value          TEXT NOT NULL,                   -- 当前值（用户修改即覆写）
    original_value TEXT,                            -- 抽取初值；仅被用户改过后非空（审计）
    kind           TEXT NOT NULL DEFAULT 'item'
                   CHECK (kind IN ('item', 'table')),   -- table：同构表格要点（§9.3）
    occurrences    INTEGER NOT NULL DEFAULT 1,      -- 同 (规范名,单位,值) 出现次数
    status         TEXT NOT NULL DEFAULT 'candidate'
                   CHECK (status IN ('candidate', 'confirmed', 'modified', 'rejected')),
    source         TEXT NOT NULL DEFAULT 'extracted'
                   CHECK (source IN ('extracted', 'user')),
    citations_json TEXT NOT NULL DEFAULT '[]',      -- §8.3 结构化 citation + 展示串，≤5 条
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (project_id, canonical_name, unit, value)
);
CREATE INDEX idx_param_items_project ON param_items(project_id, status);

-- 大纲：Markdown 唯一真相，每项目单行（A4/T-9）
CREATE TABLE outlines (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    content_md TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed')),
    version    INTEGER NOT NULL DEFAULT 1,          -- 生成/确认各 +1
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 章节（A4/A5/A8/A10）
CREATE TABLE chapters (
    id                  TEXT PRIMARY KEY,           -- uuid4 hex
    project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    order_index         INTEGER NOT NULL,           -- 1 起，与大纲解析顺序一致
    title               TEXT NOT NULL,
    level               INTEGER NOT NULL CHECK (level BETWEEN 1 AND 4),  -- # ~ ####
    outline_note        TEXT NOT NULL DEFAULT '',   -- 大纲中该章要点（写作上下文）
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'writing', 'awaiting_confirm',
                                          'confirmed', 'stale', 'failed')),
    content_md          TEXT NOT NULL DEFAULT '',
    summary             TEXT NOT NULL DEFAULT '',   -- ≤300 字结构化摘要（A5）
    summary_source_hash TEXT,                       -- sha256(content_md)；不等即 summary_stale
    review_issues_json  TEXT NOT NULL DEFAULT '[]', -- 最后一轮评审 issues（UI 展示）
    stale_reasons_json  TEXT NOT NULL DEFAULT '[]', -- A10：参数变更原因列表
    truncated           INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1)),
    error_code          TEXT,                       -- failed 时 model_error/context_overflow/interrupted
    error_message       TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE (project_id, order_index)
);
CREATE INDEX idx_chapters_project ON chapters(project_id, status);

-- 评审记录（A8/T-11）
CREATE TABLE chapter_reviews (
    id          TEXT PRIMARY KEY,
    chapter_id  TEXT NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    round       INTEGER NOT NULL,                   -- 0 起；每版正文只评审 1 次
    issues_json TEXT NOT NULL DEFAULT '[]',
    revised_md  TEXT NOT NULL DEFAULT '',           -- 该轮评审后的正文（最后一轮即待确认稿）
    applied     INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1)),  -- 该轮后是否触发重写
    created_at  TEXT NOT NULL,
    UNIQUE (chapter_id, round)
);

-- 前序摘要压缩缓存（A7/T-12）
CREATE TABLE chapter_rollups (
    project_id         TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    upto_order_index   INTEGER NOT NULL,            -- 覆盖第 1..upto 章（含）
    content            TEXT NOT NULL,
    source_chapter_ids TEXT NOT NULL DEFAULT '[]',  -- JSON 数组（失效排查用）
    created_at         TEXT NOT NULL,
    PRIMARY KEY (project_id, upto_order_index)
);

-- 写作运行记录（§5.5）
CREATE TABLE writing_runs (
    id            TEXT PRIMARY KEY,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    chapter_id    TEXT REFERENCES chapters(id) ON DELETE SET NULL,
    kind          TEXT NOT NULL
                  CHECK (kind IN ('params_extract', 'outline', 'chapter', 'experience')),
    status        TEXT NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    model         TEXT NOT NULL DEFAULT '',
    error_code    TEXT,
    error_message TEXT,
    meta_json     TEXT NOT NULL DEFAULT '{}',       -- 进度/计数（如 candidate_count）
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    updated_at    TEXT NOT NULL
);
CREATE INDEX idx_writing_runs_project ON writing_runs(project_id, started_at);
CREATE INDEX idx_writing_runs_status ON writing_runs(status);

-- 经验条目（A9/T-8）
CREATE TABLE experiences (
    id                INTEGER PRIMARY KEY,          -- FTS 外部内容锚点（同 chunks）
    project_id        TEXT REFERENCES projects(id) ON DELETE CASCADE,  -- global 为 NULL
    scope             TEXT NOT NULL CHECK (scope IN ('project', 'global')),
    category          TEXT NOT NULL
                      CHECK (category IN ('preference', 'structure', 'review', 'param')),
    content           TEXT NOT NULL,                -- ≤120 字
    source            TEXT NOT NULL
                      CHECK (source IN ('edit', 'rewrite', 'review', 'template', 'exemplar')),
    source_chapter_id TEXT REFERENCES chapters(id) ON DELETE SET NULL,
    adopt_count       INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    CHECK ((scope = 'project') = (project_id IS NOT NULL))
);
CREATE INDEX idx_experiences_project ON experiences(project_id, category);
CREATE INDEX idx_experiences_global ON experiences(scope, category);

CREATE VIRTUAL TABLE experiences_fts USING fts5(
    content,
    content = 'experiences',
    content_rowid = 'id',
    tokenize = 'trigram'
);

CREATE TRIGGER experiences_ai AFTER INSERT ON experiences BEGIN
    INSERT INTO experiences_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER experiences_ad AFTER DELETE ON experiences BEGIN
    INSERT INTO experiences_fts(experiences_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER experiences_au AFTER UPDATE ON experiences BEGIN
    INSERT INTO experiences_fts(experiences_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO experiences_fts(rowid, content) VALUES (new.id, new.content);
END;
