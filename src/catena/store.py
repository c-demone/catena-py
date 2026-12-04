# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The run store: every run, job and event catena has seen, in one SQLite file
(~/.catena/catena.db, or $CATENA_HOME/catena.db). Event based: the current
state of a run is its latest events, so the job monitor can show history and
not only a snapshot. v0.6.0 puts the same interface on Postgres.

    runs    one row per run (manifest, profile, paths, status)
    jobs    one row per job (Slurm id, dependencies, state, details)
    events  append-only: run_submitted, job_submitted, state_changed,
            details, run_finished, and the job driver's own events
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

SCHEMA_VERSION = 1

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
    status        TEXT DEFAULT 'RUNNING'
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
"""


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

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or default_path())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # one connection shared by threads (the monitor refreshes in a worker),
        # every use serialised by a lock
        self._db = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
        self._lock = threading.RLock()
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA foreign_keys = ON')
        self._db.execute('PRAGMA journal_mode = WAL')
        self._db.executescript(SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
        self._db.commit()

    @_locked
    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._db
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
            db.execute("""INSERT OR REPLACE INTO runs (run_id, manifest, profile, cluster_profile,
                          lux_root, remote, work_dir, log_dir, submitted, status)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (record['run_id'], record.get('manifest'), record.get('profile'),
                        record.get('cluster_profile'), record.get('lux_root'),
                        int(bool(record.get('remote'))), record.get('work_dir'),
                        record.get('log_dir'), _submitted(record, ts), status))
            db.execute("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (record['run_id'], None, _submitted(record, ts), 'run_submitted',
                        _dump({'jobs': len(record.get('jobs', []))})))
            for i, job in enumerate(record.get('jobs', [])):
                db.execute("""INSERT OR REPLACE INTO jobs (run_id, name, position, job_id,
                              depends_on, inputs, outputs, stdout, stderr, state)
                              VALUES (?,?,?,?,?,?,?,?,?,?)""",
                           (record['run_id'], job['name'], i,
                            None if job.get('jobid') is None else str(job['jobid']),
                            _dump(job.get('depends_on') or {}), _dump(job.get('inputs') or {}),
                            _dump(job.get('outputs') or []), job.get('stdout'),
                            job.get('stderr'), job.get('state')))
                if job.get('jobid') is not None:
                    db.execute("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                               (record['run_id'], job['name'], _submitted(record, ts),
                                'job_submitted', _dump({'job_id': job['jobid']})))

    @_locked
    def record_state(self, run_id: str, job: str, state: Optional[str],
                     ts: Optional[float] = None) -> bool:
        """Store a job's state; adds a state_changed event when it changed."""
        if state is None:
            return False
        row = self._db.execute("SELECT state FROM jobs WHERE run_id=? AND name=?",
                               (run_id, job)).fetchone()
        old = row['state'] if row else None
        if old == state:
            return False
        with self._tx() as db:
            db.execute("UPDATE jobs SET state=? WHERE run_id=? AND name=?", (state, run_id, job))
            db.execute("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (run_id, job, ts or time.time(), 'state_changed',
                        _dump({'from': old, 'to': state})))
        return True

    @_locked
    def set_details(self, run_id: str, job: str, details: Dict[str, Any]) -> None:
        with self._tx() as db:
            db.execute("UPDATE jobs SET details=? WHERE run_id=? AND name=?",
                       (_dump(details), run_id, job))

    @_locked
    def add_event(self, run_id: str, job: Optional[str], kind: str,
                  data: Optional[Dict[str, Any]] = None, ts: Optional[float] = None,
                  source: str = 'catena') -> bool:
        """Append an event. Driver events are stored once even if read again."""
        with self._tx() as db:
            cur = db.execute("""INSERT OR IGNORE INTO events (run_id, job, ts, kind, source, data)
                                VALUES (?,?,?,?,?,?)""",
                             (run_id, job, ts or time.time(), kind, source, _dump(data)))
        return cur.rowcount > 0

    @_locked
    def finish_run(self, run_id: str, status: str, ts: Optional[float] = None) -> None:
        ts = ts or time.time()
        row = self._db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row and row['status'] == status:
            return
        with self._tx() as db:
            db.execute("UPDATE runs SET status=?, finished=? WHERE run_id=?", (status, ts, run_id))
            db.execute("INSERT INTO events (run_id, job, ts, kind, data) VALUES (?,?,?,?,?)",
                       (run_id, None, ts, 'run_finished', _dump({'status': status})))

    # ---------- reading ----------

    @_locked
    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        row = self._db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        run = dict(row)
        run['remote'] = bool(run['remote'])
        run['jobs'] = [self._job(r) for r in self._db.execute(
            "SELECT * FROM jobs WHERE run_id=? ORDER BY position", (run_id,))]
        return run

    @_locked
    def find_run(self, prefix: str) -> Optional[str]:
        """A run id from its full id or an unambiguous prefix ('latest' works too)."""
        if prefix == 'latest':
            row = self._db.execute("SELECT run_id FROM runs ORDER BY submitted DESC LIMIT 1").fetchone()
            return row['run_id'] if row else None
        rows = self._db.execute("SELECT run_id FROM runs WHERE run_id = ? OR run_id LIKE ?",
                                (prefix, prefix + '%')).fetchall()
        exact = [r['run_id'] for r in rows if r['run_id'] == prefix]
        if exact:
            return exact[0]
        return rows[0]['run_id'] if len(rows) == 1 else None

    @_locked
    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._db.execute("""
            SELECT r.*, COUNT(j.name) AS job_count,
                   SUM(j.state = 'COMPLETED') AS completed
            FROM runs r LEFT JOIN jobs j ON j.run_id = r.run_id
            GROUP BY r.run_id ORDER BY r.submitted DESC LIMIT ?""", (limit,))
        return [dict(r) for r in rows]

    @_locked
    def events(self, run_id: str, job: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM events WHERE run_id=?"
        args: list = [run_id]
        if job:
            sql += " AND job=?"
            args.append(job)
        rows = self._db.execute(sql + " ORDER BY ts, id", args)
        return [{**dict(r), 'data': _load(r['data']) or {}} for r in rows]

    @staticmethod
    def _job(row: sqlite3.Row) -> Dict[str, Any]:
        job = dict(row)
        for key in ('depends_on', 'inputs', 'outputs', 'details'):
            job[key] = _load(job[key])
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


def open_store(path: Optional[Path] = None) -> RunStore:
    """The store at `path` (default: ~/.catena/catena.db), migrating old records once."""
    store = RunStore(path)
    marker = store._db.execute("SELECT value FROM meta WHERE key='json_imported'").fetchone()
    if marker is None:
        store.import_json_records(store.path.parent / 'runs')
        with store._tx() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('json_imported', '1')")
    return store
