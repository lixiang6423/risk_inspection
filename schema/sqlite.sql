-- 风险巡查预警库（SQLite）
-- 迁移到 MySQL/PostgreSQL/Oracle 时，将 TEXT 改为对应的大文本类型，
-- NUMERIC 改为 DECIMAL(18,2)/NUMBER(18,2)，并按数据库语法调整自增/索引。

CREATE TABLE IF NOT EXISTS risk_run (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    source_files TEXT,
    total_rows TEXT,
    valid_rows TEXT,
    alert_count INTEGER NOT NULL DEFAULT 0,
    project_ledger_alert_count INTEGER NOT NULL DEFAULT 0,
    fragmented_alert_count INTEGER NOT NULL DEFAULT 0,
    config_snapshot TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS risk_alert (
    alert_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    alert_key TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    rule_code TEXT NOT NULL,
    sub_rule TEXT,
    period_type TEXT NOT NULL,
    period_key TEXT NOT NULL,
    business_date TEXT,
    unit_name TEXT,
    unit_type TEXT,
    project_id TEXT,
    project_name TEXT,
    category TEXT,
    supplier_name TEXT,
    supplier_code TEXT,
    budget_amount NUMERIC,
    deal_amount NUMERIC,
    risk_description TEXT,
    matched_rules TEXT,
    group_key TEXT,
    group_id TEXT,
    window_start TEXT,
    window_end TEXT,
    window_total NUMERIC,
    window_project_count INTEGER,
    related_project_ids TEXT,
    evidence_json TEXT,
    severity TEXT,
    status TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, alert_key)
);

CREATE TABLE IF NOT EXISTS risk_indicator (
    run_id TEXT NOT NULL,
    indicator_code TEXT NOT NULL,
    indicator_name TEXT,
    period_type TEXT NOT NULL,
    period_key TEXT NOT NULL,
    unit_name TEXT NOT NULL,
    indicator_value NUMERIC NOT NULL,
    value_unit TEXT,
    numerator NUMERIC,
    denominator NUMERIC,
    PRIMARY KEY (run_id, indicator_code, period_type, period_key, unit_name)
);

CREATE TABLE IF NOT EXISTS risk_data_quality (
    run_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    issue_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    issue_count INTEGER,
    detail TEXT,
    samples TEXT,
    PRIMARY KEY (run_id, source_name, issue_type, reason)
);

CREATE TABLE IF NOT EXISTS risk_data_quality_detail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    source_name TEXT,
    row_number INTEGER,
    project_id TEXT,
    project_name TEXT,
    unit_name TEXT,
    status TEXT,
    issue_type TEXT,
    reason TEXT,
    detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_risk_alert_run ON risk_alert(run_id);
CREATE INDEX IF NOT EXISTS idx_risk_alert_period ON risk_alert(period_type, period_key);
CREATE INDEX IF NOT EXISTS idx_risk_alert_unit ON risk_alert(unit_name);
CREATE INDEX IF NOT EXISTS idx_risk_alert_project ON risk_alert(project_id);
CREATE INDEX IF NOT EXISTS idx_risk_alert_key ON risk_alert(alert_key);
CREATE INDEX IF NOT EXISTS idx_risk_alert_group_id ON risk_alert(group_id);
CREATE INDEX IF NOT EXISTS idx_risk_indicator_run ON risk_indicator(run_id);
CREATE INDEX IF NOT EXISTS idx_risk_quality_run ON risk_data_quality(run_id);
CREATE INDEX IF NOT EXISTS idx_risk_quality_detail_run ON risk_data_quality_detail(run_id);
