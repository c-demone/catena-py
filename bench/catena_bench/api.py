# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E6: the API and live streams under load (booklet section 8, procedure e6.typ, C-155).

Three parts.

**seed-store** fills a run store (SQLite or Postgres) with seeded history: N finished
runs of 3 to 9 jobs each, about 30 events a run, spread over the past year between 20
owners. It writes rows in batches with the store's own connection, so the schema is
whatever catena's migrations made, and records what it seeded in the store's `meta`
table so a second call with the same arguments does nothing.

**api** steps (`measure = "api"`) start `catena serve` on a seeded store and send it
requests at a fixed rate for a while, in the mix catena-app makes: the runs list, a
run's detail, its timeline and its events (logs are left out: seeded runs have no log
files). Requests go out on a schedule, whether or not earlier ones have answered (an
open loop, as k6's constant-arrival-rate does), so a slow server shows as latency, not
as a lower rate. Per endpoint it records the median and p95 in milliseconds, and the
errors, the rate achieved and the server's memory.

**streams** steps (`measure = "streams"`) start a few real runs of sleeping jobs, open
N server-sent event streams spread over them, and add a numbered `bench_tick` event to
each run's record every few seconds, as a job's driver would. When the runs end, each
stream must have received every tick of its run (`missed_events`), each within 5
seconds of being added (`late_events`). While the streams are open the runs list is
timed too (`list_during_streams_p95_ms`): a server busy holding streams must still
answer.

**slowest** (`catena-bench slowest`) prints the query plans of the store queries
behind the slowest calls.
"""
from __future__ import annotations

import json
import os
import random
import signal
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .stats import percentile

#: the requests catena-app makes, and how often (the monitor polls a run's detail and
#: timeline while it's open; the runs page lists runs)
MIX = (('list', 0.30), ('detail', 0.30), ('timeline', 0.20), ('events', 0.20))
LATE_S = 5.0
SIZES = {'0': 0, '10k': 10_000, '100k': 100_000, '300k': 300_000}
#: seeded runs end before this moment (2027-01-01), so a seed gives the same history,
#: run ids included, whenever it's run
ANCHOR = 1798761600.0


def size_of(text: str) -> int:
    """'100k' -> 100000 (also plain numbers)."""
    text = str(text).strip().lower()
    if text in SIZES:
        return SIZES[text]
    return int(float(text[:-1]) * 1000) if text.endswith('k') else int(text)


# ── seeding a store ─────────────────────────────────────────────────────────────────

def open_bench_store(url: str):
    """catena's run store at `url` (a path, sqlite:///path or postgresql://...)."""
    from catena.store import open_store
    return open_store(url)


def seed_store(url: str, runs: int, events: int = 30, seed: int = 6,
               echo: Callable[[str], None] = lambda s: None) -> Dict[str, Any]:
    """Fill the store at `url` with `runs` finished runs and about `events` events
    each. Returns counts and the seconds it took."""
    store = open_bench_store(url)
    key = f'catena-bench seed {seed} {runs} {events}'
    if store.meta_get('bench_seed') == key:
        n = store._q('SELECT COUNT(*) AS n FROM runs').fetchone()['n']
        echo(f'  already seeded ({n:,} runs)')
        return {'runs': n, 'seconds': 0.0, 'skipped': True}
    rng = random.Random(seed)
    t0 = time.monotonic()
    now = ANCHOR
    batch_runs, batch_jobs, batch_events = [], [], []
    n_jobs = n_events = 0
    ph = store.PARAM
    sql_run = ('INSERT INTO runs (run_id, manifest, profile, cluster_profile, lux_root, '
               'remote, work_dir, log_dir, submitted, finished, status, owner) VALUES '
               f"({', '.join([ph] * 12)})")
    sql_job = ('INSERT INTO jobs (run_id, name, position, job_id, depends_on, inputs, '
               f"outputs, state) VALUES ({', '.join([ph] * 8)})")
    sql_event = ('INSERT INTO events (run_id, job, ts, kind, source, data) VALUES '
                 f"({', '.join([ph] * 6)})")
    per_job = max(1, (events - 2) // 3)          # submitted, running, ended per job
    job_id = 1_000_000

    def flush() -> None:
        nonlocal batch_runs, batch_jobs, batch_events
        if not batch_runs:
            return
        with store._lock:
            if store.dialect == 'sqlite':
                db = store._db
                db.executemany(sql_run, batch_runs)
                db.executemany(sql_job, batch_jobs)
                db.executemany(sql_event, batch_events)
                db.commit()
            else:
                with store._db.transaction():
                    cur = store._db.cursor()
                    cur.executemany(sql_run, batch_runs)
                    cur.executemany(sql_job, batch_jobs)
                    cur.executemany(sql_event, batch_events)
        batch_runs, batch_jobs, batch_events = [], [], []

    for i in range(runs):
        submitted = now - rng.uniform(0, 365 * 86400)
        stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime(submitted))
        run_id = f'{stamp}-{i:06x}'
        jobs = max(3, min(9, per_job + rng.randint(-2, 2)))
        failed = rng.random() < 0.08
        status = 'FAILED' if failed else 'COMPLETED'
        t = submitted
        batch_runs.append((run_id, f'/home/u{i % 20:02d}/project{i % 7}/catena.yml', 'lab',
                           'lab', '/shared/lux', 0, None, None, submitted, None, status,
                           f'u{i % 20:02d}'))
        batch_events.append((run_id, None, t, 'run_submitted', 'catena',
                             json.dumps({'jobs': jobs})))
        for k in range(jobs):
            name = f'step{k}'
            state = 'FAILED' if failed and k == jobs - 1 else 'COMPLETED'
            job_id += 1
            deps = {'afterok': [f'step{k - 1}']} if k else {}
            batch_jobs.append((run_id, name, k, str(job_id), json.dumps(deps), '{}', '[]',
                               state))
            batch_events.append((run_id, name, t, 'job_submitted', 'catena',
                                 json.dumps({'job_id': job_id})))
            t += rng.uniform(1, 120)
            batch_events.append((run_id, name, t, 'state_changed', 'catena',
                                 json.dumps({'from': 'PENDING', 'to': 'RUNNING'})))
            t += rng.uniform(10, 1800)
            batch_events.append((run_id, name, t, 'state_changed', 'catena',
                                 json.dumps({'from': 'RUNNING', 'to': state})))
        batch_events.append((run_id, None, t, 'run_finished', 'catena',
                             json.dumps({'status': status})))
        batch_runs[-1] = batch_runs[-1][:9] + (t,) + batch_runs[-1][10:]
        n_jobs += jobs
        n_events += 2 + 3 * jobs
        if len(batch_runs) >= 2000:
            flush()
            if (i + 1) % 20000 == 0:
                echo(f'  {i + 1:,} runs')
    flush()
    store.meta_set('bench_seed', key)
    seconds = time.monotonic() - t0
    out = {'runs': runs, 'jobs': n_jobs, 'events': n_events, 'seconds': round(seconds, 1)}
    if store.dialect == 'sqlite':
        store._db.execute('ANALYZE')
        out['mb'] = round(Path(store.path).stat().st_size / 1024 / 1024, 1)
    else:
        store._q('ANALYZE')
        out['mb'] = round(store._q('SELECT pg_database_size(current_database()) AS b')
                          .fetchone()['b'] / 1024 / 1024, 1)
    store.close()
    return out


def store_url(kind: str, size: str, values: Dict[str, Any]) -> str:
    """Where the seeded store of one kind and size lives: a SQLite file per size in
    {data}/e6, or a Postgres database per size next to {postgres}'s."""
    n = size_of(size)
    if kind == 'sqlite':
        return str(Path(str(values['data'])) / 'e6' / f'store-{n}.db')
    base = str(values.get('postgres') or '')
    if not base:
        raise ValueError('no Postgres: set postgres = "postgresql://..." in lab.toml '
                         'or CATENA_BENCH_POSTGRES')
    return _pg_database(base, f'catena_bench_e6_{n}')


def _pg_database(base: str, name: str) -> str:
    """The URL of database `name` on base's server, created if it isn't there."""
    import psycopg
    from urllib.parse import urlsplit, urlunsplit
    with psycopg.connect(base.replace('postgresql+psycopg://', 'postgresql://'),
                         autocommit=True) as db:
        if db.execute('SELECT 1 FROM pg_database WHERE datname = %s', (name,)).fetchone() is None:
            db.execute(f'CREATE DATABASE "{name}"')
    u = urlsplit(base)
    return urlunsplit((u.scheme, u.netloc, '/' + name, u.query, u.fragment))


# ── catena serve ────────────────────────────────────────────────────────────────────

def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Server:
    """`catena serve` on one store, for the length of a `with` block."""

    def __init__(self, command: str, store: str, log: Path, env: Dict[str, str]):
        self.port = free_port()
        self.token = 'catena-bench'
        self.url = f'http://127.0.0.1:{self.port}'
        self.command = command.replace('{port}', str(self.port)).replace('{api_token}', self.token)
        self.env = {**env, 'CATENA_STORE': store}
        self.log = log
        self.p: Optional[subprocess.Popen] = None

    def __enter__(self) -> 'Server':
        import requests
        self.log.parent.mkdir(parents=True, exist_ok=True)
        out = open(self.log, 'w')
        self.p = subprocess.Popen(self.command, shell=True, executable='/bin/bash',
                                  env=self.env, stdout=out, stderr=subprocess.STDOUT,
                                  start_new_session=True)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if self.p.poll() is not None:
                raise RuntimeError(f'catena serve exited ({self.p.returncode}): see {self.log}')
            try:
                if requests.get(f'{self.url}/api/v1/health', timeout=2).ok:
                    return self
            except requests.RequestException:
                pass
            time.sleep(0.3)
        raise RuntimeError(f'catena serve did not answer in 60 s: see {self.log}')

    def rss_mb(self) -> Optional[float]:
        """The server's resident memory (the uvicorn process and its children)."""
        if self.p is None:
            return None
        total, pids = 0, [self.p.pid]
        try:
            out = subprocess.run(['pgrep', '-g', str(self.p.pid)], capture_output=True,
                                 text=True).stdout.split()
            pids = [int(x) for x in out] or pids
        except (OSError, ValueError):
            pass
        for pid in pids:
            try:
                for line in Path(f'/proc/{pid}/status').read_text().splitlines():
                    if line.startswith('VmRSS:'):
                        total += int(line.split()[1])
            except OSError:
                continue
        return round(total / 1024, 1) if total else None

    def __exit__(self, *exc) -> None:
        if self.p and self.p.poll() is None:
            try:
                os.killpg(self.p.pid, signal.SIGTERM)
                self.p.wait(10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


# ── load ────────────────────────────────────────────────────────────────────────────

def sample_runs(url: str, n: int = 500, seed: int = 6) -> List[str]:
    """Run ids to ask about: a seeded sample, so every repetition asks about the same."""
    store = open_bench_store(url)
    ids = [r['run_id'] for r in store._q('SELECT run_id FROM runs')]
    store.close()
    random.Random(seed).shuffle(ids)
    return ids[:n]


def paths(kind: str, run_id: Optional[str]) -> str:
    if kind == 'list':
        return '/api/v1/runs?limit=50'
    return {'detail': f'/api/v1/runs/{run_id}', 'timeline': f'/api/v1/runs/{run_id}/timeline',
            'events': f'/api/v1/runs/{run_id}/events'}[kind]


def load(server_url: str, token: str, rate: float, seconds: float, run_ids: List[str],
         seed: int = 6, workers: int = 64) -> Dict[str, Any]:
    """Send `rate` requests a second for `seconds`, on schedule, and time each one."""
    import requests
    rng = random.Random(seed)
    kinds = [k for k, _ in MIX]
    weights = [w for _, w in MIX]
    plan = [(i / rate, k, rng.choice(run_ids) if run_ids and k != 'list' else None)
            for i, k in enumerate(rng.choices(kinds, weights, k=int(rate * seconds)))]
    if not run_ids:
        plan = [(t, 'list', None) for t, _, _ in plan]
    local = threading.local()
    results: List[Tuple[str, float, bool]] = []
    lock = threading.Lock()
    headers = {'Authorization': f'Bearer {token}'}

    def one(kind: str, run_id: Optional[str]) -> None:
        s = getattr(local, 's', None)
        if s is None:
            s = local.s = requests.Session()
        t = time.perf_counter()
        try:
            ok = s.get(server_url + paths(kind, run_id), headers=headers, timeout=10).ok
        except requests.RequestException:
            ok = False
        ms = (time.perf_counter() - t) * 1000
        with lock:
            results.append((kind, ms, ok))

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for at, kind, run_id in plan:
            wait = start + at - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            pool.submit(one, kind, run_id)
    took = time.perf_counter() - start
    m: Dict[str, Any] = {'requests': len(results),
                         'errors': sum(1 for _, _, ok in results if not ok),
                         'achieved_rps': round(len(results) / took, 1)}
    for kind in kinds:
        ms = sorted(x for k, x, ok in results if k == kind and ok)
        if ms:
            m[f'{kind}_p50_ms'] = round(percentile(ms, 50), 2)
            m[f'{kind}_p95_ms'] = round(percentile(ms, 95), 2)
    return m


# ── streams ─────────────────────────────────────────────────────────────────────────

class Stream(threading.Thread):
    """One client of GET /runs/{id}/stream: records every bench_tick it receives."""

    def __init__(self, server_url: str, token: str, run_id: str, interval: float):
        super().__init__(daemon=True)
        self.url = f'{server_url}/api/v1/runs/{run_id}/stream?interval={interval}&token={token}'
        self.run_id = run_id
        self.ticks: Dict[int, float] = {}        # seq -> seconds late
        self.connected: Optional[float] = None
        self.ended = False
        self.error: Optional[str] = None
        self.stop = threading.Event()

    def run(self) -> None:
        import requests
        try:
            with requests.get(self.url, stream=True, timeout=(10, 120)) as r:
                if not r.ok:
                    self.error = f'HTTP {r.status_code}'
                    return
                self.connected = time.time()
                kind = None
                for line in r.iter_lines(decode_unicode=True):
                    if self.stop.is_set():
                        return
                    if line.startswith('event: '):
                        kind = line[7:]
                    elif line.startswith('data: ') and kind == 'event':
                        e = json.loads(line[6:])
                        if e.get('kind') == 'bench_tick':
                            seq = int(e['data']['seq'])
                            self.ticks.setdefault(seq, time.time() - float(e['data']['sent']))
                    elif line.startswith('data: ') and kind == 'end':
                        self.ended = True
                        return
        except Exception as e:                    # noqa: BLE001 - recorded, not raised
            self.error = f'{type(e).__name__}: {e}'[:200]


def run_streams(server: Server, store_url_: str, live_runs: List[str], streams: int,
                seconds: float, every: float, interval: float,
                finish: Callable[[], None], probe_every: float = 2.0) -> Dict[str, Any]:
    """Open `streams` streams over the live runs, add a tick to each run every `every`
    seconds for `seconds`, then end the runs (`finish`) and count what each stream got."""
    import requests
    clients = [Stream(server.url, server.token, live_runs[i % len(live_runs)], interval)
               for i in range(streams)]
    for c in clients:
        c.start()
    time.sleep(min(10.0, 1 + streams * 0.02))     # let them connect
    store = open_bench_store(store_url_)
    sent: Dict[str, List[int]] = {r: [] for r in live_runs}
    list_ms: List[float] = []
    seq, end = 0, time.time() + seconds
    next_probe = time.time()
    while time.time() < end:
        seq += 1
        for r in live_runs:
            store.add_event(r, None, 'bench_tick', {'seq': seq, 'sent': time.time()})
            sent[r].append(seq)
        tick_end = time.time() + every
        while time.time() < tick_end:
            if time.time() >= next_probe:
                t = time.perf_counter()
                try:
                    ok = requests.get(f'{server.url}/api/v1/runs?limit=50&refresh=false',
                                      headers={'Authorization': f'Bearer {server.token}'},
                                      timeout=10).ok
                except requests.RequestException:
                    ok = False
                list_ms.append((time.perf_counter() - t) * 1000 if ok else 10_000.0)
                next_probe = time.time() + probe_every
            time.sleep(0.1)
    # every tick has been added; give the streams two of their intervals to send them
    time.sleep(2 * interval + 1)
    rss = server.rss_mb()
    finish()
    for c in clients:
        c.join(timeout=max(30.0, 4 * interval))
        c.stop.set()
    store.close()
    missed = late = connected = 0
    errors: List[str] = []
    for c in clients:
        if c.connected:
            connected += 1
        if c.error:
            errors.append(c.error)
        want = sent[c.run_id]
        missed += sum(1 for s in want if s not in c.ticks)
        late += sum(1 for s in want if s in c.ticks and c.ticks[s] > LATE_S)
    m = {'streams_open': connected, 'stream_errors': len(errors),
         'missed_events': missed, 'late_events': late,
         'ticks_sent': sum(len(v) for v in sent.values()),
         'server_rss_mb': rss}
    if list_ms:
        m['list_during_streams_p95_ms'] = round(percentile(sorted(list_ms), 95), 1)
    if errors:
        m['note'] = f'{len(errors)} stream(s) failed, e.g. {errors[0]}'
    return m


# ── the slowest queries ─────────────────────────────────────────────────────────────

def explain(url: str, run_id: Optional[str] = None) -> List[str]:
    """The plans of the queries behind the runs list and a run's detail."""
    store = open_bench_store(url)
    if run_id is None:
        row = store._q('SELECT run_id FROM runs ORDER BY submitted DESC LIMIT 1').fetchone()
        run_id = row['run_id'] if row else ''
    queries = {
        'runs list (store.list_runs)': (store.list_runs_sql()
                                        if hasattr(store, 'list_runs_sql') else None, [50]),
        "a run's jobs (store.get_run)": ('SELECT * FROM jobs WHERE run_id=? ORDER BY position',
                                         [run_id]),
        "a run's events (store.events)": ('SELECT * FROM events WHERE run_id=? ORDER BY ts, id',
                                          [run_id]),
    }
    lines = [f'{store!r}']
    for name, (sql, args) in queries.items():
        if sql is None:
            continue
        lines.append(f'\n-- {name}\n{" ".join(sql.split())}')
        prefix = 'EXPLAIN QUERY PLAN ' if store.dialect == 'sqlite' else 'EXPLAIN ANALYZE '
        for row in store._q(prefix + sql, args):
            row = dict(row)
            lines.append('   ' + str(row.get('detail') or row.get('QUERY PLAN') or row))
    store.close()
    return lines
