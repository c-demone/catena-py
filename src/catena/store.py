# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The run store: every run, job and event catena has seen, in one SQLite file
(~/.catena/catena.db, or $CATENA_HOME/catena.db). Event based: the current
state of a run is its latest events, so the job monitor can show history and
not only a snapshot.

The SQL is portable: SQLite here, and the enterprise edition runs the same class on
Postgres by overriding `connect()`, `SCHEMA`, `PARAM` and `_tx()`. The schema changes
by numbered migrations (catena.migrations), applied when the store is opened or by
`catena migrate`.

`open_store()` picks the backend from $CATENA_STORE: a path or sqlite:///path
(default ~/.catena/catena.db), or a URL whose scheme a plug-in registers under the
`catena.stores` entry points (postgresql://...).

    runs      one row per run (manifest, profile, paths, status, owner)

    jobs    one row per job (Slurm id, dependencies, state, details); a job
            whose outputs were reused from an earlier run has no Slurm id,
            state REUSED and `reused_from` = that run
    events  append-only: run_submitted, job_submitted, job_reused, state_changed,
            details, run_cancelled, run_finished, and the job driver's own events
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from . import migrations

# the newest of catena's own migrations (catena.migrations.CATENA); also kept in meta
SCHEMA_VERSION = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT PRIMARY KEY,
    manifest      TEXT,
    profile       TEXT,
    cluster_profile TEXT,
    lux_root      TEXT,
    remote        INTEGER DEFAULT 0,
    work_dir      TEXT,
    log_dir       TEXT,
    submitted     REAL,
    finished      REAL,
    status        TEXT DEFAULT 'RUNNING',
    owner         TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    run_id      TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
    name        TEXT,
    position    INTEGER,
    job_id      TEXT,
    depends_on  TEXT,
    inputs      TEXT,
    outputs     TEXT,
    stdout      TEXT,
    stderr      TEXT,
    state       TEXT,
    details     TEXT,
    PRIMARY KEY (run_id, name)
);
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  TEXT REFERENCES runs(run_id) ON DELETE CASCADE,
    job     TEXT,
    ts      REAL,
    kind    TEXT,
    source  TEXT DEFAULT 'catena',
    data    TEXT
);
CREATE INDEX IF NOT EXISTS events_run ON events(run_id, ts);
CREATE UNIQUE INDEX IF NOT EXISTS events_driver_once
    ON events(run_id, job, ts, kind) WHERE source = 'driver';
CREATE TABLE IF NOT EXISTS sessions (
    id        TEXT PRIMARY KEY,
    cluster   TEXT,
    job_id    TEXT,
    port      INTEGER,
    folder    TEXT,
    created   REAL,
    state     TEXT,
    owner     TEXT
);
"""

# The tables and columns below are migration catena 4 (catena.migrations), which makes
# them on a new database and adds what's missing on one made before 0.9. A change to
# the schema from now on is a new migration there, not an edit here.

# tables added since 0.7, in SQL every store runs as written (SQLite and Postgres),
# so a store that brings its own SCHEMA gets them too. Times are DOUBLE PRECISION, not
# REAL: on Postgres REAL is a 4-byte float, which rounds a Unix time to about 2 minutes
ADDED_TABLES = """
CREATE TABLE IF NOT EXISTS clusters (
    name        TEXT PRIMARY KEY,
    fields      TEXT NOT NULL,
    updated     DOUBLE PRECISION,
    updated_by  TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id       TEXT PRIMARY KEY,
    ts       DOUBLE PRECISION NOT NULL,
    actor    TEXT,
    action   TEXT NOT NULL,
    target   TEXT,
    outcome  TEXT,
    detail   TEXT,
    source   TEXT
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit (ts);
CREATE TABLE IF NOT EXISTS leases (
    name     TEXT PRIMARY KEY,
    holder   TEXT NOT NULL,
    expires  DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS cluster_overrides (
    name        TEXT,
    owner       TEXT,
    fields      TEXT NOT NULL,
    updated     DOUBLE PRECISION,
    PRIMARY KEY (name, owner)
);
"""

# columns added since schema 1: (table, column, type); added where missing
ADDED_COLUMNS = [('runs', 'owner', 'TEXT'), ('sessions', 'owner', 'TEXT'),
                 # 0.7: a run started from an earlier one (retry, or a sub-graph
                 # reusing its outputs), and jobs whose outputs came from another run
                 ('runs', 'parent_run', 'TEXT'), ('jobs', 'reused_from', 'TEXT'),
                 # 0.7.1: webhooks to call when the run ends; job arrays (their
                 # size and parameters) and the latest state of each task
                 ('runs', 'notify', 'TEXT'), ('jobs', 'array', 'TEXT'),
                 ('jobs', 'tasks', 'TEXT'),
                 # 0.8: the run's code snapshot (hash, size, files)
                 ('runs', 'code', 'TEXT')]


def _locked(method):
    """Run a RunStore method while holding the store's lock."""
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


def catena_home() -> Path:
    return Path(os.environ.get('CATENA_HOME') or Path.home() / '.catena').expanduser()


def default_path() -> Path:
    return catena_home() / 'catena.db'


def _dump(value) -> Optional[str]:
    return None if value is None else json.dumps(value)


def _load(value):
    return None if value is None else json.loads(value)


class RunStore:
    """The run store on SQLite. A store for another database overrides `connect()`,
    `SCHEMA` and `PARAM` (its DB-API parameter marker); the SQL is otherwise shared.

    Read result rows by column name (`row['name']`, `dict(row)`), never by position:
    Postgres rows are dicts. CI runs the tests on Postgres too ($CATENA_TEST_POSTGRES)."""

    SCHEMA = SCHEMA
    PARAM = '?'
    MIGRATIONS = migrations.CATENA                # a plug-in's store adds its own

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or default_path())
        # one connection shared by threads (the monitor refreshes in a worker),
        # every use serialised by a lock
        self._lock = threading.RLock()
        self._db = self.connect()
        self._setup()

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        db.execute('PRAGMA journal_mode = WAL')
        return db

    def _setup(self) -> None:
        """Bring the schema up to date, or check it is (CATENA_MIGRATE; see migrations)."""
        with self._lock:
            migrations.on_open(self)

    # ---------- what migrations need from a database ----------
    #
    # SQLite and Postgres (catena-enterprise's store, whose connection is psycopg's).
    # Another database's store overrides these three.

    @property
    def dialect(self) -> str:
        """'sqlite' or 'postgres'; migrations branch on it where the SQL differs."""
        return 'sqlite' if isinstance(self._db, sqlite3.Connection) else 'postgres'

    def _has_table(self, name: str) -> bool:
        if self.dialect == 'sqlite':
            sql = "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name=?"
        else:                                     # in the schema the search path finds
            sql = "SELECT 1 AS found WHERE to_regclass(?) IS NOT NULL"
        return self._q(sql, (name,)).fetchone() is not None

    @contextmanager
    def _migration_tx(self) -> Iterator["RunStore"]:
        """A transaction that only one process at a time can hold, so a replica applying
        the same migration waits for this one and then finds it done. Both databases run
        DDL inside a transaction, so a migration that fails part way leaves nothing.

        SQLite: BEGIN IMMEDIATE takes the database's write lock at once. Postgres: an
        advisory lock, held until the transaction ends."""
        with self._lock:
            if self.dialect != 'sqlite':
                with self._tx() as db:
                    db._q("SELECT pg_advisory_xact_lock(?)", (migrations.LOCK_ID,))
                    yield db
                return
            if self._db.in_transaction:
                self._db.commit()
            self._db.execute('BEGIN IMMEDIATE')
            try:
                yield self
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def _columns(self, table: str) -> List[str]:
        cur = self._db.execute(f'SELECT * FROM {table} WHERE 1=0')
        return [d[0] for d in cur.description]

    def _q(self, sql: str, args=()):
        """Execute SQL written with `?` markers (translated for other databases)."""
        if self.PARAM != '?':
            sql = sql.replace('?', self.PARAM)
        return self._db.execute(sql, tuple(args))

    def commit(self) -> None:
        self._db.commit()

    @_locked
    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self) -> Iterator["RunStore"]:
        try:
            yield self
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise

    # ---------- writing ----------

    @_locked
    def add_run(self, record: Dict[str, Any], ts: Optional[float] = None,
                status: str = 'RUNNING') -> None:
        """A submitted run (Manifest.run_record()) with its jobs and first events."""
        ts = ts or time.time()
        with self._tx() as db:
            db._q("""INSERT INTO runs (run_id, manifest, profile, cluster_profile,
                          lux_root, remote, work_dir, log_dir, submitted, status, owner,
                          parent_run, notify, code, pipeline, optimize)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT (run_id) DO UPDATE SET manifest=excluded.manifest,
                          profile=excluded.profile, cluster_profile=excluded.cluster_profile,
                          lux_root=excluded.lux_root, remote=excluded.remote,
                          work_dir=excluded.work_dir, log_dir=excluded.log_dir,
                          submitted=excluded.submitted, status=excluded.status,
                          owner=excluded.owner, parent_run=excluded.parent_run,
                          notify=excluded.notify, code=excluded.code,
                          pipeline=excluded.pipeline, optimize=excluded.optimize""",
                       (record['run_id'], record.get('manifest'), record.get('profile'),
                        record.get('cluster_profile'), record.get('lux_root'),
                        int(bool(record.get('remote'))), record.get('work_dir'),
                        record.get('log_dir'), _submitted(record, ts), status,
                        record.get('owner') or _owner(), record.get('parent_run'),
                        _dump(record.get('notify')) if record.get('notify') else None,
                        _dump(record.get('code')) if record.get('code') else None,
                        record.get('pipeline') or record.get('manifest'),
                        _dump(record.get('optimize')) if record.get('optimize') else None))
            db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (record['run_id'], None, _submitted(record, ts), 'run_submitted',
                        _dump({'jobs': len(record.get('jobs', []))})))
            for i, job in enumerate(record.get('jobs', [])):
                db._q("""INSERT INTO jobs (run_id, name, position, job_id,
                              depends_on, inputs, outputs, stdout, stderr, state, reused_from,
                              "array", code, requested)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT (run_id, name) DO UPDATE SET position=excluded.position,
                              job_id=excluded.job_id, depends_on=excluded.depends_on,
                              inputs=excluded.inputs, outputs=excluded.outputs,
                              stdout=excluded.stdout, stderr=excluded.stderr,
                              state=excluded.state, reused_from=excluded.reused_from,
                              "array"=excluded."array", code=excluded.code,
                              requested=excluded.requested
                         """,
                           (record['run_id'], job['name'], i,
                            None if job.get('jobid') is None else str(job['jobid']),
                            _dump(job.get('depends_on') or {}), _dump(job.get('inputs') or {}),
                            _dump(job.get('outputs') or []), job.get('stdout'),
                            job.get('stderr'), job.get('state'), job.get('reused_from'),
                            _dump(job.get('array')) if job.get('array') else None,
                            job.get('code'),
                            _dump(job.get('requested')) if job.get('requested') else None))
                if job.get('jobid') is not None:
                    db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                               (record['run_id'], job['name'], _submitted(record, ts),
                                'job_submitted', _dump({'job_id': job['jobid']})))
                elif job.get('reused_from'):
                    db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                               (record['run_id'], job['name'], _submitted(record, ts),
                                'job_reused', _dump({'from': job['reused_from']})))

    @_locked
    def set_job_id(self, run_id: str, job: str, job_id) -> None:
        """A job of a recorded run was accepted by Slurm: store its id, as it happens."""
        if job_id is None:
            return
        with self._tx() as db:
            db._q("UPDATE jobs SET job_id=? WHERE run_id=? AND name=?",
                  (str(job_id), run_id, job))
            db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                  (run_id, job, time.time(), 'job_submitted', _dump({'job_id': job_id})))

    @_locked
    def record_state(self, run_id: str, job: str, state: Optional[str],
                     ts: Optional[float] = None) -> bool:
        """Store a job's state; adds a state_changed event when it changed."""
        if state is None:
            return False
        row = self._q("SELECT state FROM jobs WHERE run_id=? AND name=?",
                               (run_id, job)).fetchone()
        old = row['state'] if row else None
        if old == state:
            return False
        with self._tx() as db:
            db._q("UPDATE jobs SET state=? WHERE run_id=? AND name=?", (state, run_id, job))
            db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (run_id, job, ts or time.time(), 'state_changed',
                        _dump({'from': old, 'to': state})))
        return True

    @_locked
    def set_details(self, run_id: str, job: str, details: Dict[str, Any]) -> None:
        with self._tx() as db:
            db._q("UPDATE jobs SET details=? WHERE run_id=? AND name=?",
                       (_dump(details), run_id, job))

    @_locked
    def set_tasks(self, run_id: str, job: str, tasks: List[Dict[str, Any]]) -> None:
        """The latest state of a job array's tasks: [{index, state, exit_code}]."""
        slim = [{k: t.get(k) for k in ('index', 'state', 'exit_code')} for t in tasks]
        with self._tx() as db:
            db._q("UPDATE jobs SET tasks=? WHERE run_id=? AND name=?",
                  (_dump(slim), run_id, job))

    @_locked
    def add_event(self, run_id: str, job: Optional[str], kind: str,
                  data: Optional[Dict[str, Any]] = None, ts: Optional[float] = None,
                  source: str = 'catena') -> bool:
        """Append an event. Driver events are stored once even if read again."""
        with self._tx() as db:
            cur = db._q("""INSERT INTO events (run_id, job, ts, kind, source, data)
                                VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                             (run_id, job, ts or time.time(), kind, source, _dump(data)))
        return cur.rowcount > 0

    @_locked
    def finish_run(self, run_id: str, status: str, ts: Optional[float] = None) -> bool:
        """Record how the run ended. True only for the call that changed it, so two
        processes seeing the same run end don't both act on it (notifications)."""
        ts = ts or time.time()
        with self._tx() as db:
            cur = db._q("UPDATE runs SET status=?, finished=? WHERE run_id=? "
                        "AND (status IS NULL OR status <> ?)", (status, ts, run_id, status))
            if cur.rowcount == 0:
                return False
            db._q("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (run_id, None, ts, 'run_finished', _dump({'status': status})))
        return True

    # ---------- reading ----------

    @_locked
    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        row = self._q("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        run = dict(row)
        run['remote'] = bool(run['remote'])
        run['notify'] = _load(run.get('notify'))
        run['code'] = _load(run.get('code'))
        run['optimize'] = _load(run.get('optimize'))
        run['jobs'] = [self._job(r) for r in self._q(
            "SELECT * FROM jobs WHERE run_id=? ORDER BY position", (run_id,))]
        return run

    @_locked
    def find_run(self, prefix: str, owner: Optional[str] = None) -> Optional[str]:
        """A run id from its full id or an unambiguous prefix ('latest' works too),
        only among `owner`'s runs when given."""
        mine, args = (' AND owner = ?', [owner]) if owner is not None else ('', [])
        if prefix == 'latest':
            row = self._q(f"SELECT run_id FROM runs WHERE 1=1{mine} "
                          "ORDER BY submitted DESC LIMIT 1", args).fetchone()
            return row['run_id'] if row else None
        rows = self._q(f"SELECT run_id FROM runs WHERE (run_id = ? OR run_id LIKE ?){mine}",
                       [prefix, prefix + '%'] + args).fetchall()
        exact = [r['run_id'] for r in rows if r['run_id'] == prefix]
        if exact:
            return exact[0]
        return rows[0]['run_id'] if len(rows) == 1 else None

    # ---------- the audit log (catena.audit) ----------

    @_locked
    def add_audit(self, e: Dict[str, Any]) -> None:
        with self._tx() as db:
            db._q("INSERT INTO audit (id, ts, actor, action, target, outcome, detail, source) "
                  "VALUES (?,?,?,?,?,?,?,?)",
                  (e['id'], e['ts'], e.get('actor'), e['action'], e.get('target'),
                   e.get('outcome'), _dump(e.get('detail') or {}), e.get('source')))

    @_locked
    def list_audit(self, since: Optional[float] = None, until: Optional[float] = None,
                   actor: Optional[str] = None, action: Optional[str] = None,
                   limit: int = 1000) -> List[Dict[str, Any]]:
        where, args = [], []
        if since is not None:
            where.append("ts >= ?"); args.append(since)
        if until is not None:
            where.append("ts < ?"); args.append(until)
        if actor:
            where.append("actor = ?"); args.append(actor)
        if action:
            where.append("(action = ? OR action LIKE ?)"); args += [action, f"{action}.%"]
        sql = ("SELECT id, ts, actor, action, target, outcome, detail, source FROM audit"
               + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY ts DESC LIMIT ?")
        out = []
        for r in self._q(sql, (*args, int(limit))):
            row = dict(r)
            row['detail'] = _load(row['detail']) or {}
            out.append(row)
        return out

    # ---------- leases: one replica does a piece of background work ----------

    @_locked
    def take_lease(self, name: str, holder: str, ttl: float) -> bool:
        """Hold `name` for `ttl` seconds. True if `holder` has it now: it was free,
        had expired, or `holder` already held it (renewed). Works on every store, so
        replicas of a team server need nothing but the database they share."""
        now = time.time()
        try:
            with self._tx() as db:
                cur = db._q("UPDATE leases SET holder=?, expires=? WHERE name=? "
                            "AND (holder=? OR expires<?)", (holder, now + ttl, name, holder, now))
                if cur.rowcount == 1:
                    return True
                if db._q("SELECT 1 FROM leases WHERE name=?", (name,)).fetchone():
                    return False                     # someone else holds it
                db._q("INSERT INTO leases (name, holder, expires) VALUES (?,?,?)",
                      (name, holder, now + ttl))
            return True
        except Exception:                            # another replica inserted first
            return False

    @_locked
    def release_lease(self, name: str, holder: str) -> None:
        with self._tx() as db:
            db._q("DELETE FROM leases WHERE name=? AND holder=?", (name, holder))

    # ---------- cluster profiles (catena.clusters with CATENA_CLUSTERS=store) ----------

    @_locked
    def cluster_rows(self) -> Dict[str, Dict[str, Any]]:
        """Every stored cluster profile: name -> fields as saved."""
        return {r['name']: _load(r['fields']) for r in
                self._q("SELECT name, fields FROM clusters ORDER BY name")}

    @_locked
    def put_cluster(self, name: str, fields: Dict[str, Any], by: Optional[str] = None,
                    create: bool = False) -> bool:
        """Add or replace a profile. With `create`, False if the name is taken."""
        with self._tx() as db:
            exists = db._q("SELECT 1 FROM clusters WHERE name=?", (name,)).fetchone()
            if exists and create:
                return False
            if exists:
                db._q("UPDATE clusters SET fields=?, updated=?, updated_by=? WHERE name=?",
                      (_dump(fields), time.time(), by, name))
            else:
                db._q("INSERT INTO clusters (name, fields, updated, updated_by) VALUES (?,?,?,?)",
                      (name, _dump(fields), time.time(), by))
        return True

    @_locked
    def delete_cluster(self, name: str) -> bool:
        with self._tx() as db:
            gone = db._q("DELETE FROM clusters WHERE name=?", (name,)).rowcount
            db._q("DELETE FROM cluster_overrides WHERE name=?", (name,))
        return bool(gone)

    @_locked
    def cluster_overrides(self, owner: str) -> Dict[str, Dict[str, Any]]:
        """One user's own settings, per cluster."""
        return {r['name']: _load(r['fields']) for r in
                self._q("SELECT name, fields FROM cluster_overrides WHERE owner=?", (owner,))}

    @_locked
    def put_cluster_override(self, name: str, owner: str, fields: Dict[str, Any]) -> None:
        with self._tx() as db:
            db._q("DELETE FROM cluster_overrides WHERE name=? AND owner=?", (name, owner))
            if fields:
                db._q("INSERT INTO cluster_overrides (name, owner, fields, updated) VALUES (?,?,?,?)",
                      (name, owner, _dump(fields), time.time()))

    @_locked
    def meta_get(self, key: str) -> Optional[str]:
        row = self._q("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else row['value']

    @_locked
    def meta_set(self, key: str, value: str) -> None:
        with self._tx() as db:
            db._q("DELETE FROM meta WHERE key=?", (key,))
            db._q("INSERT INTO meta VALUES (?, ?)", (key, value))

    @_locked
    def code_in_use(self) -> Dict[str, set]:
        """Lux root -> the code snapshot hashes its recorded runs use (catena gc)."""
        out: Dict[str, set] = {}
        for row in self._q("SELECT lux_root, remote, code FROM runs WHERE lux_root IS NOT NULL"):
            row = dict(row)
            hashes = out.setdefault(row['lux_root'], set())
            code = _load(row.get('code'))
            if code and code.get('hash'):
                hashes.add(code['hash'])
        return out

    @_locked
    def remote_lux_roots(self) -> set:
        return {r['lux_root'] for r in
                self._q("SELECT DISTINCT lux_root FROM runs WHERE remote = 1")}

    #: the columns of the runs list
    LIST_COLUMNS = ('r.run_id, r.manifest, r.profile, r.cluster_profile, r.lux_root, r.remote, '
                    'r.work_dir, r.log_dir, r.submitted, r.finished, r.status, r.owner, '
                    'r.parent_run')

    def list_runs_sql(self, owner: bool = False) -> str:
        """The runs list's query (? for the owner when `owner`, then the limit).

        The page of runs is chosen first, from the index on (owner,) submitted, and only
        those runs' jobs are counted. Counting every run's jobs and then keeping the
        newest took 1.4 s with 100,000 runs on SQLite (test plan E6); this is a few ms
        whatever the store's size."""
        cols = self.LIST_COLUMNS
        where = 'WHERE owner = ? ' if owner else ''
        return f"""
            SELECT {cols}, COUNT(j.name) AS job_count,
                   SUM(CASE WHEN j.state = 'COMPLETED' THEN 1 ELSE 0 END) AS completed
            FROM (SELECT * FROM runs {where}ORDER BY submitted DESC LIMIT ?) r
            LEFT JOIN jobs j ON j.run_id = r.run_id
            GROUP BY {cols} ORDER BY r.submitted DESC"""

    @_locked
    def list_runs(self, limit: int = 20, owner: Optional[str] = None) -> List[Dict[str, Any]]:
        """Recent runs, newest first; only `owner`'s when given."""
        args = ([owner] if owner is not None else []) + [limit]
        rows = self._q(self.list_runs_sql(owner is not None), args)
        return [dict(r) for r in rows]

    @_locked
    def unfinished_with_notify(self, days: float = 7) -> List[str]:
        """Runs still running that have webhooks, submitted in the last `days`."""
        rows = self._q("SELECT run_id FROM runs WHERE notify IS NOT NULL "
                       "AND status IN ('RUNNING', 'UNKNOWN') AND submitted > ?",
                       (time.time() - days * 86400,))
        return [r['run_id'] for r in rows]

    @_locked
    def latest_run_of(self, manifest: str, owner: Optional[str] = None) -> Optional[str]:
        """The newest run of a manifest (by its path), only among `owner`'s when given."""
        mine, args = (' AND owner = ?', [owner]) if owner is not None else ('', [])
        row = self._q(f"SELECT run_id FROM runs WHERE manifest = ?{mine} "
                      "ORDER BY submitted DESC LIMIT 1", [str(manifest)] + args).fetchone()
        return row['run_id'] if row else None

    @_locked
    def events(self, run_id: str, job: Optional[str] = None,
               after: int = 0) -> List[Dict[str, Any]]:
        """A run's events in order; only those with an id above `after` when given (a
        stream's next look)."""
        sql = "SELECT * FROM events WHERE run_id=?"
        args: list = [run_id]
        if job:
            sql += " AND job=?"
            args.append(job)
        if after:
            sql += " AND id > ?"
            args.append(after)
        rows = self._q(sql + " ORDER BY ts, id", args)
        return [{**dict(r), 'data': _load(r['data']) or {}} for r in rows]

    # ---------- insights (catena.insights) ----------

    @_locked
    def pipelines(self, owner: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        """Pipelines with recorded runs, most recently run first: {pipeline, manifest,
        runs, last_submitted}. Only `owner`'s runs when given."""
        where, args = ('WHERE owner = ? ', [owner]) if owner is not None else ('', [])
        rows = self._q(f"""SELECT pipeline, MAX(manifest) AS manifest, COUNT(*) AS runs,
                                  MAX(submitted) AS last_submitted
                           FROM runs {where}GROUP BY pipeline
                           ORDER BY last_submitted DESC LIMIT ?""", args + [limit])
        return [dict(r) for r in rows if r['pipeline']]

    @_locked
    def pipeline_runs(self, pipeline: str, limit: int = 20,
                      owner: Optional[str] = None) -> List[Dict[str, Any]]:
        """A pipeline's newest runs, newest first, each with its jobs (as get_run)."""
        mine, args = (' AND owner = ?', [owner]) if owner is not None else ('', [])
        runs = [dict(r) for r in self._q(
            f"SELECT * FROM runs WHERE pipeline = ?{mine} ORDER BY submitted DESC LIMIT ?",
            [pipeline] + args + [limit])]
        if not runs:
            return []
        marks = ','.join('?' for _ in runs)
        jobs: Dict[str, List[Dict[str, Any]]] = {}
        for r in self._q(f"SELECT * FROM jobs WHERE run_id IN ({marks}) ORDER BY position",
                         [r['run_id'] for r in runs]):
            jobs.setdefault(r['run_id'], []).append(self._job(r))
        for run in runs:
            run['remote'] = bool(run['remote'])
            run['code'] = _load(run.get('code'))
            run['optimize'] = _load(run.get('optimize'))
            run['jobs'] = jobs.get(run['run_id'], [])
        return runs

    @_locked
    def tuning(self, pipeline: str, owner: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """job -> {overrides, paused, reason, updated, updated_by} for a pipeline."""
        rows = self._q("SELECT * FROM tuning WHERE pipeline = ? AND owner = ?",
                       (pipeline, owner or ''))
        return {r['job']: {**dict(r), 'overrides': _load(r['overrides']) or {},
                           'paused': bool(r['paused'])} for r in rows}

    @_locked
    def put_tuning(self, pipeline: str, job: str, owner: Optional[str] = None,
                   overrides: Optional[Dict[str, Any]] = None, paused: Optional[bool] = None,
                   reason: Optional[str] = None, by: Optional[str] = None) -> None:
        """Change a job's tuning row; what isn't given stays as it was."""
        with self._tx() as db:
            row = db._q("SELECT * FROM tuning WHERE pipeline = ? AND job = ? AND owner = ?",
                        (pipeline, job, owner or '')).fetchone()
            row = dict(row) if row else {}
            new_overrides = (overrides if overrides is not None
                             else _load(row.get('overrides')) or {})
            new_paused = int(paused if paused is not None else bool(row.get('paused')))
            db._q("""INSERT INTO tuning (pipeline, job, owner, overrides, paused, reason,
                                         updated, updated_by)
                     VALUES (?,?,?,?,?,?,?,?)
                     ON CONFLICT (pipeline, job, owner) DO UPDATE SET
                         overrides=excluded.overrides, paused=excluded.paused,
                         reason=excluded.reason, updated=excluded.updated,
                         updated_by=excluded.updated_by""",
                  (pipeline, job, owner or '', _dump(new_overrides), new_paused,
                   reason if reason is not None else row.get('reason'), time.time(), by))

    @_locked
    def delete_tuning(self, pipeline: str, job: str, owner: Optional[str] = None) -> bool:
        with self._tx() as db:
            cur = db._q("DELETE FROM tuning WHERE pipeline = ? AND job = ? AND owner = ?",
                        (pipeline, job, owner or ''))
            return (cur.rowcount or 0) > 0

    @staticmethod
    def _job(row: sqlite3.Row) -> Dict[str, Any]:
        job = dict(row)
        for key in ('depends_on', 'inputs', 'outputs', 'details', 'array', 'tasks',
                    'requested'):
            job[key] = _load(job.get(key))
        job['jobid'] = job.pop('job_id')
        return job

    # ---------- migration ----------

    @_locked
    def import_json_records(self, folder: Path) -> int:
        """Bring v0.1–v0.3 run records (~/.catena/runs/*.json) into the store, once."""
        folder = Path(folder)
        if not folder.is_dir():
            return 0
        count = 0
        for path in sorted(folder.glob('*.json')):
            try:
                record = json.loads(path.read_text())
            except ValueError:
                continue
            if 'run_id' not in record or self.get_run(record['run_id']):
                continue
            # states of old runs are unknown until `catena status` asks the cluster
            self.add_run(record, ts=path.stat().st_mtime, status='UNKNOWN')
            count += 1
        return count


def _submitted(record: Dict[str, Any], default: float) -> float:
    value = record.get('submitted')
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return time.mktime(time.strptime(value[:19], '%Y-%m-%dT%H:%M:%S'))
        except ValueError:
            pass
    return default


def _owner() -> Optional[str]:
    from .identity import current
    p = current()
    return p.name if p is not None else None


STORE_FACTORIES: Dict[str, Any] = {}      # URL scheme -> callable(url) -> RunStore


def _factory(scheme: str):
    if scheme not in STORE_FACTORIES:
        from importlib.metadata import entry_points
        for ep in entry_points(group='catena.stores'):
            if ep.name == scheme:
                STORE_FACTORIES[scheme] = ep.load()
    return STORE_FACTORIES.get(scheme)


def open_store(path: Optional[Path] = None) -> RunStore:
    """The run store: `path`, else $CATENA_STORE, else ~/.catena/catena.db.

    A URL with another scheme than sqlite (postgresql://...) is opened by the plug-in
    registered for it. A SQLite store brings in v0.1–v0.3 JSON run records once."""
    target = str(path) if path is not None else os.environ.get('CATENA_STORE', '')
    if '://' in target and not target.startswith('sqlite:'):
        scheme = target.split('://', 1)[0].split('+', 1)[0]
        factory = _factory(scheme)
        if factory is None:
            raise RuntimeError(f"no run store for {scheme}:// URLs; install the plug-in "
                               f"that provides it (catena-enterprise for Postgres)")
        return factory(target)
    if target.startswith('sqlite:///'):
        target = target[len('sqlite:///'):]          # sqlite:////abs/path, sqlite:///relative
    store = RunStore(Path(target).expanduser() if target else None)
    # (a store opened without migrating, by `catena migrate`, may have no tables yet:
    # the import waits until it has them)
    if store._has_table('meta') and \
            store._q("SELECT value FROM meta WHERE key='json_imported'").fetchone() is None:
        store.import_json_records(store.path.parent / 'runs')
        with store._tx() as db:
            db._q("INSERT INTO meta VALUES ('json_imported', '1')")
    return store
