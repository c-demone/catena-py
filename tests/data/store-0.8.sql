-- A run store as catena 0.8.0 left it on SQLite (schema 4, no schema_migrations),
-- with a few rows, for the migration tests. The tables are 0.8's SCHEMA and
-- ADDED_TABLES, with the columns 0.8 added by ALTER TABLE written in.
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY, manifest TEXT, profile TEXT, cluster_profile TEXT,
    lux_root TEXT, remote INTEGER DEFAULT 0, work_dir TEXT, log_dir TEXT,
    submitted REAL, finished REAL, status TEXT DEFAULT 'RUNNING', owner TEXT,
    parent_run TEXT, notify TEXT, code TEXT);
CREATE TABLE jobs (
    run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE, name TEXT, position INTEGER,
    job_id TEXT, depends_on TEXT, inputs TEXT, outputs TEXT, stdout TEXT, stderr TEXT,
    state TEXT, details TEXT, reused_from TEXT, "array" TEXT, tasks TEXT,
    PRIMARY KEY (run_id, name));
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
    job TEXT, ts REAL, kind TEXT, source TEXT DEFAULT 'catena', data TEXT);
CREATE INDEX events_run ON events(run_id, ts);
CREATE UNIQUE INDEX events_driver_once ON events(run_id, job, ts, kind) WHERE source = 'driver';
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, cluster TEXT, job_id TEXT, port INTEGER, folder TEXT,
    created REAL, state TEXT, owner TEXT);
CREATE TABLE clusters (name TEXT PRIMARY KEY, fields TEXT NOT NULL, updated REAL, updated_by TEXT);
CREATE TABLE audit (
    id TEXT PRIMARY KEY, ts REAL NOT NULL, actor TEXT, action TEXT NOT NULL, target TEXT,
    outcome TEXT, detail TEXT, source TEXT);
CREATE INDEX audit_ts ON audit (ts);
CREATE TABLE leases (name TEXT PRIMARY KEY, holder TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE cluster_overrides (
    name TEXT, owner TEXT, fields TEXT NOT NULL, updated REAL, PRIMARY KEY (name, owner));

INSERT INTO meta VALUES ('schema', '4'), ('json_imported', '1');
INSERT INTO runs (run_id, manifest, submitted, status, owner)
    VALUES ('r08', '/p/pipeline.yml', 1766000000, 'COMPLETED', 'alice');
INSERT INTO jobs (run_id, name, position, job_id, depends_on, inputs, outputs, state)
    VALUES ('r08', 'clean', 0, '101', '{}', '{}', '[]', 'COMPLETED');
INSERT INTO events (run_id, job, ts, kind, data)
    VALUES ('r08', NULL, 1766000000, 'run_submitted', '{"jobs": 1}');
INSERT INTO clusters VALUES ('hpc', '{"backend": "slurm"}', 1766000000, 'admin');
INSERT INTO audit VALUES ('a1', 1766000000, 'alice', 'runs.submit', 'r08', 'ok', '{}', 'cli');
