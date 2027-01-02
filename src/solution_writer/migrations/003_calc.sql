-- 003_calc.sql — M4 计算书：计算项（算法实例）与执行记录（数值快照）

-- 计算项：一个项目内的算法实例；inputs_json 存人确认后的输入取值
CREATE TABLE calc_items (
    id            TEXT PRIMARY KEY,                 -- uuid4 hex
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    algorithm_key TEXT NOT NULL,                    -- services/calc/registry.py 的 key
    title         TEXT NOT NULL,
    order_index   INTEGER NOT NULL,
    inputs_json   TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'stale', 'computed', 'confirmed', 'failed')),
    latest_run_id TEXT,
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (project_id, algorithm_key)
);
CREATE INDEX idx_calc_items_project ON calc_items(project_id, order_index);

-- 执行记录：每次执行一行，保留全部历史（可复算、可审计）
CREATE TABLE calc_runs (
    id             TEXT PRIMARY KEY,
    item_id        TEXT NOT NULL REFERENCES calc_items(id) ON DELETE CASCADE,
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version        INTEGER NOT NULL,                -- 该 item 的第几次执行（1 起）
    inputs_json    TEXT NOT NULL,                   -- 本次输入快照（含上游注入值）
    value          REAL NOT NULL,
    unit           TEXT NOT NULL DEFAULT '',
    substituted    TEXT NOT NULL DEFAULT '',        -- 代入式（人读）
    latex          TEXT NOT NULL DEFAULT '',        -- 代入 LaTeX
    latex_symbolic TEXT NOT NULL DEFAULT '',        -- 符号 LaTeX
    checks_json    TEXT NOT NULL DEFAULT '[]',
    passed         INTEGER NOT NULL DEFAULT 0 CHECK (passed IN (0, 1)),
    engine         TEXT NOT NULL DEFAULT 'ast@1',
    created_at     TEXT NOT NULL,
    UNIQUE (item_id, version)
);
CREATE INDEX idx_calc_runs_item ON calc_runs(item_id, version DESC);
