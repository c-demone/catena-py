# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E7: a team server that loses a replica (booklet section 8, procedure e7.typ, C-156).

The harness starts several `catena serve` replicas on one Postgres run store, each
with its run watcher (the part that sends webhooks for runs nobody is watching; only
the replica holding the `run-watcher` lease works). It also starts a webhook receiver
that records every call. Three kinds of step (`measure = "ha"`, by the step's `mode`):

    baseline   one replica, no failures: how long from a run ending to its webhook
    chaos      N runs with a webhook, each with one replica stopped at a random moment
               (SIGTERM or SIGKILL, half each) and started again a while later. Every
               run must send exactly one webhook. When the stopped replica held the
               lease, the time until another replica holds it is the takeover time.
    resume     streams on one live run while replicas stop under them. A client whose
               replica stops reconnects to another with Last-Event-ID, as a browser's
               EventSource does through a load balancer, and must end with every event
               of the run, none twice.

The harness also counts its own submissions against the audit log (`runs.submit`
entries), which must have each one.

What the booklet's lab adds on the nightly tier, and this doesn't do: the enterprise
Compose stack with Keycloak, and a proxy between clients and replicas. Here the client
moves to the next replica itself, which tests the same server behaviour (a stream
resumed on another replica) without a proxy in between.
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .api import free_port, open_bench_store


# ── the webhook receiver ────────────────────────────────────────────────────────────

class Receiver:
    """Records every POST: (time received, the JSON body)."""

    def __init__(self):
        self.calls: List[tuple] = []
        lock = threading.Lock()
        calls = self.calls

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):            # noqa: N802 (http.server's name)
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                try:
                    data = json.loads(body or b'{}')
                except ValueError:
                    data = {'raw': body.decode(errors='replace')}
                with lock:
                    calls.append((time.time(), data))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.port = free_port()
        self.server = ThreadingHTTPServer(('127.0.0.1', self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.port}/hook'

    def for_run(self, run_id: str) -> List[tuple]:
        return [c for c in self.calls if c[1].get('run_id') == run_id]

    def close(self) -> None:
        self.server.shutdown()


# ── replicas ────────────────────────────────────────────────────────────────────────

class Replicas:
    """`catena serve` replicas on one store, each on its own port."""

    def __init__(self, n: int, command: str, store: str, env: Dict[str, str], logs: Path,
                 token: str = 'catena-bench'):
        self.command, self.store, self.token = command, store, token
        self.env = {**env, 'CATENA_STORE': store}
        self.logs = logs
        self.ports = [free_port() for _ in range(n)]
        self.procs: List[Optional[subprocess.Popen]] = [None] * n
        logs.mkdir(parents=True, exist_ok=True)

    def url(self, i: int) -> str:
        return f'http://127.0.0.1:{self.ports[i]}'

    def start(self, i: int, wait: bool = True) -> None:
        import requests
        cmd = (self.command.replace('{port}', str(self.ports[i]))
               .replace('{api_token}', self.token))
        out = open(self.logs / f'replica{i}.log', 'a')
        self.procs[i] = subprocess.Popen(cmd, shell=True, executable='/bin/bash', env=self.env,
                                         stdout=out, stderr=subprocess.STDOUT,
                                         start_new_session=True)
        end = time.monotonic() + 60
        while wait and time.monotonic() < end:
            try:
                if requests.get(f'{self.url(i)}/api/v1/health', timeout=2).ok:
                    return
            except requests.RequestException:
                time.sleep(0.3)
        if wait:
            raise RuntimeError(f'replica {i} did not start: see {self.logs}/replica{i}.log')

    def up(self) -> List[int]:
        return [i for i, p in enumerate(self.procs) if p is not None and p.poll() is None]

    def stop(self, i: int, how: str = 'term') -> None:
        """Stop replica i as `docker stop` (term: SIGTERM, then a wait) or `docker kill`
        (kill: SIGKILL, nothing runs on the way out) would."""
        p = self.procs[i]
        if p is None or p.poll() is not None:
            return
        try:
            os.killpg(p.pid, signal.SIGTERM if how == 'term' else signal.SIGKILL)
            p.wait(15)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.procs[i] = None

    def pids(self, i: int) -> List[int]:
        p = self.procs[i]
        if p is None:
            return []
        out = subprocess.run(['pgrep', '-g', str(p.pid)], capture_output=True, text=True).stdout
        return [int(x) for x in out.split()] or [p.pid]

    def close(self) -> None:
        for i in range(len(self.procs)):
            self.stop(i, 'term')


def lease(store, name: str = 'run-watcher') -> Optional[Dict[str, Any]]:
    """Who holds the lease now (a row whose time hasn't run out), or None."""
    row = store._q('SELECT holder, expires FROM leases WHERE name=?', (name,)).fetchone()
    if row is None or float(row['expires']) < time.time():
        return None
    return dict(row)


def holder_pid(holder: str) -> Optional[int]:
    """A watcher names itself host:pid:random (catena.notify.RunWatcher)."""
    try:
        return int(holder.split(':')[1])
    except (IndexError, ValueError):
        return None


# ── the runs it submits ─────────────────────────────────────────────────────────────

def write_manifest(folder: Path, cluster: str, hook: str, job_s: int) -> Path:
    """Two short jobs and a webhook on every ending."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'e7.yml'
    path.write_text(
        '---\n# catena-bench E7: a short run with a webhook\n'
        f'version: 1.0\ncluster_profile: {cluster}\n'
        f'notify:\n  - url: {hook}\n'
        'job_options:\n  - small: &small {cpus_per_task: 1, tasks: 1, memory_per_node: 64, '
        'time_limit: 5}\n'
        'jobs:\n'
        f'  - first:\n      command: sleep {job_s}\n      job: *small\n'
        '  - second:\n      command: sleep 1\n'
        '      dependencies: {afterok: [first]}\n      job: *small\n')
    return path


def submit(replicas: Replicas, i: int, manifest: Path, run_id: str, partition: str) -> bool:
    import requests
    r = requests.post(f'{replicas.url(i)}/api/v1/runs',
                      headers={'Authorization': f'Bearer {replicas.token}'},
                      json={'path': str(manifest), 'run_id': run_id, 'partition': partition},
                      timeout=60)
    return r.status_code == 201


# ── one repetition of each mode ─────────────────────────────────────────────────────

def run_baseline_or_chaos(mode: str, replicas: Replicas, receiver: Receiver,
                          values: Dict[str, Any], token: str, rng: random.Random,
                          echo: Callable[[str], None]) -> Dict[str, Any]:
    """Submit `runs` runs `every` seconds apart; in chaos mode stop one replica during
    each. Returns lists of per-run and per-stop measurements."""
    n = int(values.get('runs', 5))
    every = float(values.get('every', 5))
    job_s = int(values.get('job_s', 10))
    restart_after = float(values.get('restart_after', 10))
    grace = float(values.get('grace', 120))
    manifest = write_manifest(Path(values['work']), str(values['cluster']), receiver.url, job_s)
    store = open_bench_store(replicas.store)
    run_ids = [f'{token}-{k:03d}' for k in range(n)]
    submitted, takeovers, stops = [], [], []
    restarts: List[tuple] = []                        # (when, replica)
    for k, run_id in enumerate(run_ids):
        target = rng.choice(replicas.up())
        if submit(replicas, target, manifest, run_id, str(values.get('partition', ''))):
            submitted.append(run_id)
        if mode == 'chaos':
            # one replica stops at a random moment while this run goes on
            time.sleep(rng.uniform(0, job_s))
            pick = str(values.get('stop', 'random'))
            if pick == 'holder':
                # a watcher takes the lease on its first look: wait for a live one to
                # hold it, and for the last takeover to be over, so each is timed alone
                wait_until = time.time() + 2 * float(values.get('watch', 60)) + 240
                while time.time() < wait_until and (
                        _holder(replicas, store) is None
                        or any('took' not in t for t in takeovers)):
                    _tick(replicas, store, restarts, takeovers)
                    time.sleep(0.5)
            held = lease(store)
            holder = _holder(replicas, store)
            # stop = random (the booklet's), holder (always the lease's: more takeovers
            # to time), or other (never the lease's)
            choices = replicas.up()
            if pick == 'holder' and holder is not None:
                choices = [holder]
            elif pick == 'other' and holder is not None and len(choices) > 1:
                choices = [i for i in choices if i != holder]
            victim = rng.choice(choices)
            how = str(values.get('how')) if values.get('how') in ('term', 'kill') \
                else rng.choice(('term', 'kill'))
            had_lease = victim == holder
            t_stop = time.time()
            replicas.stop(victim, how)
            stops.append({'replica': victim, 'how': how, 'had_lease': had_lease})
            restarts.append((t_stop + restart_after, victim))
            if had_lease:
                takeovers.append({'stopped': t_stop, 'how': how, 'old': held['holder']})
        # start replicas whose minute is up, and note lease moves meanwhile
        end = time.time() + every
        while time.time() < end:
            _tick(replicas, store, restarts, takeovers)
            time.sleep(0.5)
    # let every run end and every webhook arrive
    deadline = time.time() + grace + job_s
    while time.time() < deadline:
        _tick(replicas, store, restarts, takeovers)
        if all(receiver.for_run(r) for r in submitted) and not restarts:
            break
        time.sleep(1)
    time.sleep(float(values.get('settle', 5)))       # a second webhook would show by now
    for when, i in restarts:
        replicas.start(i)
    per_run = []
    for run_id in submitted:
        rec = store.get_run(run_id) or {}
        calls = receiver.for_run(run_id)
        row = {'run_id': run_id, 'webhooks': len(calls), 'status': rec.get('status')}
        # from the moment the last job ended on the cluster (sacct's End), which is
        # what a user waits from; the run's own `finished` is when catena noticed
        ends = [(j.get('details') or {}).get('end_time') for j in rec.get('jobs') or []]
        ends = [float(e) for e in ends if e]
        if calls and ends:
            row['hook_delay_s'] = round(calls[0][0] - max(ends), 2)
        per_run.append(row)
    audit = {r['target'] for r in store.list_audit(action='runs.submit', limit=100000)
             if str(r.get('target', '')).startswith(token)}
    store.close()
    return {'runs': per_run, 'submitted': len(submitted), 'asked': n, 'stops': stops,
            'takeovers': [t.get('took') for t in takeovers],
            'takeovers_pending': sum(1 for t in takeovers if 'took' not in t),
            'audit_missing': len(set(submitted) - audit)}


def _holder(replicas: Replicas, store) -> Optional[int]:
    """The replica whose watcher holds the lease now, or None."""
    held = lease(store)
    if not held:
        return None
    pid = holder_pid(held['holder'])
    return next((i for i in replicas.up() if pid in replicas.pids(i)), None)


def _tick(replicas: Replicas, store, restarts: List[tuple], takeovers: List[dict]) -> None:
    now = time.time()
    for item in list(restarts):
        if item[0] <= now:
            replicas.start(item[1])
            restarts.remove(item)
    pending = [t for t in takeovers if 'took' not in t]
    if pending:
        # taken over: a live replica other than the stopped one holds the lease now
        held = lease(store)
        if held and _holder(replicas, store) is not None:
            for t in pending:
                if held['holder'] != t['old']:
                    t['took'] = round(now - t['stopped'], 1)


def run_resume(replicas: Replicas, values: Dict[str, Any], token: str, rng: random.Random,
               echo: Callable[[str], None]) -> Dict[str, Any]:
    """Streams on one live run; replicas stop under them; each stream must end with every
    event of the run once."""
    streams = int(values.get('streams', 10))
    seconds = float(values.get('seconds', 60))
    stop_every = float(values.get('stop_every', 15))
    restart_after = float(values.get('restart_after', 10))
    manifest = Path(values['work']) / 'live.yml'
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        '---\n# catena-bench E7: a run that stays live while streams follow it\n'
        f'version: 1.0\ncluster_profile: {values["cluster"]}\n'
        'job_options:\n  - live: &live {cpus_per_task: 1, tasks: 1, memory_per_node: 64, '
        f'time_limit: {int(seconds // 60) + 5}}}\n'
        f'jobs:\n  - sleeper:\n      command: sleep {int(seconds) + 300}\n      job: *live\n')
    run_id = f'{token}-live'
    if not submit(replicas, rng.choice(replicas.up()), manifest, run_id,
                  str(values.get('partition', ''))):
        return {'note': 'the live run was not accepted'}
    store = open_bench_store(replicas.store)
    clients = [Follower(replicas, run_id, k, float(values.get('interval', 2)))
               for k in range(streams)]
    for c in clients:
        c.start()
    seq, end = 0, time.time() + seconds
    next_stop = time.time() + stop_every
    restarts: List[tuple] = []
    stops = 0
    while time.time() < end:
        seq += 1
        store.add_event(run_id, None, 'bench_tick', {'seq': seq, 'sent': time.time()})
        if time.time() >= next_stop and len(replicas.up()) > 1:
            victim = rng.choice(replicas.up())
            replicas.stop(victim, rng.choice(('term', 'kill')))
            restarts.append((time.time() + restart_after, victim))
            stops += 1
            next_stop = time.time() + stop_every
        for item in list(restarts):
            if item[0] <= time.time():
                replicas.start(item[1])
                restarts.remove(item)
        time.sleep(1)
    for _, i in restarts:
        replicas.start(i)
    time.sleep(2 * float(values.get('interval', 2)) + 2)
    import requests
    requests.post(f'{replicas.url(replicas.up()[0])}/api/v1/runs/{run_id}/cancel',
                  headers={'Authorization': f'Bearer {replicas.token}'}, timeout=60)
    for c in clients:
        c.join(timeout=60)
        c.stop.set()
    every_id = {e['id'] for e in store.events(run_id)}
    store.close()
    missing = repeated = reconnects = 0
    for c in clients:
        got = c.ids
        repeated += len(got) - len(set(got))
        # events stored after the stream ended aren't the stream's to have
        missing += len({i for i in every_id if i <= c.last_seen_max} - set(got))
        reconnects += c.reconnects
    return {'streams': streams, 'replica_stops': stops, 'reconnects': reconnects,
            'missing_events': missing, 'repeated_events': repeated,
            'streams_ended': sum(1 for c in clients if c.ended)}


class Follower(threading.Thread):
    """A stream client that moves to the next replica when its replica goes, resuming
    with Last-Event-ID (as EventSource does by itself)."""

    def __init__(self, replicas: Replicas, run_id: str, k: int, interval: float):
        super().__init__(daemon=True)
        self.replicas, self.run_id, self.k, self.interval = replicas, run_id, k, interval
        self.ids: List[int] = []
        self.last_seen_max = 0
        self.reconnects = 0
        self.ended = False
        self.stop = threading.Event()

    def run(self) -> None:
        import requests
        attempt = self.k
        last: Optional[int] = None
        first = True
        while not self.stop.is_set() and not self.ended:
            up = self.replicas.up()
            if not up:
                time.sleep(0.5)
                continue
            i = up[attempt % len(up)]
            attempt += 1
            headers = {'Authorization': f'Bearer {self.replicas.token}'}
            if last is not None:
                headers['Last-Event-ID'] = str(last)
            if not first:
                self.reconnects += 1
            first = False
            try:
                url = f'{self.replicas.url(i)}/api/v1/runs/{self.run_id}/stream?interval={self.interval}'
                with requests.get(url, headers=headers, stream=True, timeout=(5, 30)) as r:
                    kind, eid = None, None
                    for line in r.iter_lines(decode_unicode=True):
                        if line.startswith('id: '):
                            eid = int(line[4:])
                        elif line.startswith('event: '):
                            kind = line[7:]
                        elif line.startswith('data: '):
                            if kind == 'event' and eid is not None:
                                self.ids.append(eid)
                                last = eid if last is None else max(last, eid)
                                self.last_seen_max = max(self.last_seen_max, eid)
                            elif kind == 'end':
                                self.ended = True
                                return
                            kind, eid = None, None
            except Exception:                     # noqa: BLE001 - the replica went: move on
                time.sleep(0.5)
