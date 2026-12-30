# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E1's faults: what happens to a pipeline when something breaks while it is submitted.

A fault step (`measure = "fault"`) runs one tool's `start` command on a stamped copy of
the 100-job DAG, breaks something at a random moment, lets the tool recover the way its
user would, and then counts in sacct what Slurm really did:

    kill-client   `kill -9` of the tool's whole process group during submission
    lost-answer   a submit reaches slurmrestd and is accepted, then the connection is
                  reset before the answer gets back (the classic double submit)
    restd-down    slurmrestd unreachable for `down_s` seconds during submission
    ctld-restart  the lab's `ctld_restart` command (it restarts slurmctld) mid-run

lost-answer and restd-down need a tool that talks to slurmrestd: the harness puts its own
small HTTP proxy (below) between catena and slurmrestd, the role toxiproxy has in the
booklet, so a fault hits exactly one chosen submit and the run is repeatable from its
seed. The sbatch loop and Snakemake talk to slurmctld directly, so those faults are
recorded as not applying to them.

Recovering, as a careful user would: if the tool stopped with something missing, wait
until the jobs Slurm has are finished (never retry over running jobs), then run the
tool's `recover` command once (`catena retry`, or Snakemake run again). The sbatch loop
has no recovery: a killed loop leaves half a pipeline, which is the baseline's point.

Metrics, per repetition:

    duplicates    jobs of the DAG that Slurm ran more than once (must be 0)
    submitted_twice  job names Slurm was handed more than once, run or not
    missing       jobs of the DAG that never completed, after recovery
    recovered     1 if every job completed in the end, else 0
    needed_retry  1 if the recover command had to run
    orphans       catena only: jobs Slurm has for the run that catena's run store
                  doesn't know (must be 0, or reported by `catena status`)
    recorded      catena only: 1 if catena's run store has the run at all
    answers_dropped  how many answers the proxy threw away (lost-answer: 1)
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
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from . import slurm

FAULTS = ('kill-client', 'lost-answer', 'restd-down', 'ctld-restart')
PROXY_FAULTS = {'lost-answer', 'restd-down'}
FINAL = {'COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL',
         'PREEMPTED', 'BOOT_FAIL', 'DEADLINE'}


# ── a proxy that breaks one request on purpose ─────────────────────────────────

class FaultProxy:
    """An HTTP/1.1 proxy for slurmrestd, one request per connection.

    `drop_submits` holds the ordinals (1 = the first) of job/submit requests whose
    answer is thrown away: the request goes to slurmrestd and its full answer comes
    back to the proxy, then the client's connection is reset (RST), so the client sees
    "Connection reset by peer" after the job was accepted. `refuse_until` makes every
    connection fail at once until that time.monotonic().
    """

    def __init__(self, upstream_host: str, upstream_port: int):
        self.upstream = (upstream_host, int(upstream_port))
        self.drop_submits: Set[int] = set()
        self.refuse_until = 0.0
        self.submits = 0
        self.dropped = 0
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def reset(self) -> None:
        with self.lock:
            self.drop_submits, self.refuse_until = set(), 0.0
            self.submits = self.dropped = 0

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def _serve(self) -> None:
        while not self._stop:
            try:
                client, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    @staticmethod
    def _rst(conn: socket.socket) -> None:
        """Close with a reset, as a dropped connection looks to the client."""
        import struct
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
        except OSError:
            pass
        conn.close()

    @staticmethod
    def _read_message(conn: socket.socket) -> bytes:
        """One HTTP message: headers, then a Content-Length body, or until EOF."""
        data = b''
        while b'\r\n\r\n' not in data:
            chunk = conn.recv(65536)
            if not chunk:
                return data
            data += chunk
        head, _, body = data.partition(b'\r\n\r\n')
        length = None
        for line in head.split(b'\r\n')[1:]:
            k, _, v = line.partition(b':')
            if k.strip().lower() == b'content-length':
                length = int(v.strip())
        if length is None:
            if head.startswith(b'HTTP/'):            # a response without length: to EOF
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    body += chunk
            return head + b'\r\n\r\n' + body
        while len(body) < length:
            chunk = conn.recv(65536)
            if not chunk:
                break
            body += chunk
        return head + b'\r\n\r\n' + body

    @staticmethod
    def _close_header(message: bytes) -> bytes:
        """Ask for `Connection: close`, so one connection carries one request."""
        head, sep, body = message.partition(b'\r\n\r\n')
        lines = [ln for ln in head.split(b'\r\n')
                 if not ln.lower().startswith(b'connection:')]
        return b'\r\n'.join(lines + [b'Connection: close']) + sep + body

    def _handle(self, client: socket.socket) -> None:
        try:
            if time.monotonic() < self.refuse_until:
                self._rst(client)
                return
            request = self._read_message(client)
            if not request:
                client.close()
                return
            is_submit = request.startswith(b'POST ') and b'/job/submit' in request.split(b'\r\n')[0]
            drop = False
            if is_submit:
                with self.lock:
                    self.submits += 1
                    drop = self.submits in self.drop_submits
            with socket.create_connection(self.upstream, timeout=60) as up:
                up.sendall(self._close_header(request))
                response = self._read_message(up)
            if drop:
                with self.lock:
                    self.dropped += 1
                self._rst(client)
                return
            client.sendall(self._close_header(response))
            client.close()
        except OSError:
            try:
                client.close()
            except OSError:
                pass


def faulty_profile(cluster: str, proxy: FaultProxy, out: Path) -> str:
    """A copy of the user's catena cluster profile that goes through the proxy, as
    `name@path` for `catena run --cluster`. The original profile isn't changed."""
    import yaml
    home = Path(os.environ.get('CATENA_HOME') or Path.home() / '.catena')
    conf = yaml.safe_load((home / 'conf.yml').read_text()) or {}
    profile = dict((conf.get('clusters') or {}).get(cluster) or {})
    if not profile:
        raise RuntimeError(f"no cluster profile {cluster!r} in {home / 'conf.yml'}")
    profile.update(api_host='127.0.0.1', api_port=str(proxy.port), tls_verify=False)
    profile.pop('api_url', None)
    out.write_text(yaml.safe_dump({'version': 1.0, 'clusters': {cluster: profile}}))
    return f'{cluster}@{out}'


def upstream_of(cluster: str) -> tuple:
    """Where the profile's slurmrestd is: (host, port)."""
    import yaml
    home = Path(os.environ.get('CATENA_HOME') or Path.home() / '.catena')
    conf = yaml.safe_load((home / 'conf.yml').read_text()) or {}
    profile = (conf.get('clusters') or {}).get(cluster) or {}
    return profile.get('api_host') or 'localhost', int(profile.get('api_port') or 6820)


# ── what catena's run store says ────────────────────────────────────────────────

def catena_record(run_id: str) -> Optional[dict]:
    """The run as catena recorded it, or None if catena has no such run (or isn't
    importable here). Read with catena's own code after one refresh, as `catena status`
    would: a job Slurm accepted that a killed catena didn't record is found by its tag
    then, which is what E1.3 asks of catena."""
    try:
        from catena.runs import Run, RunNotFound
    except ImportError:
        return None
    try:
        run = Run.load(run_id)
        try:
            run.refresh(events=False)
        except Exception:                # an unreachable cluster: what's stored
            pass
        return run.record
    except RunNotFound:
        return None
    except Exception:                    # a broken store is a finding, not a crash
        return None


# ── one faulted run ─────────────────────────────────────────────────────────────

def _final(jobs: List[dict]) -> bool:
    return all(j['state'] in FINAL for j in jobs)


def wait_settled(start: float, timeout: float) -> List[dict]:
    """Wait until every job submitted since `start` is finished (none at all counts, when
    a tool was stopped before it submitted anything); return them. Two quiet looks in a
    row, a second apart, so a job sacct hasn't caught up with yet isn't missed."""
    end = time.monotonic() + timeout
    jobs: List[dict] = []
    quiet = 0
    while time.monotonic() < end:
        jobs = slurm.jobs_since(start)
        if _final(jobs) and slurm.queue_size() == 0:
            quiet += 1
            if quiet >= 2:
                return jobs
        else:
            quiet = 0
        time.sleep(1)
    return jobs


def _run(cmd: str, cwd: str, env: Dict[str, str], log, timeout: float) -> Optional[int]:
    log.write(f'\n$ {cmd}\n')
    log.flush()
    p = subprocess.Popen(cmd, shell=True, stdout=log, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                         start_new_session=True, executable='/bin/bash')
    try:
        return p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        return None


def run_fault(fault: str, tool: Dict[str, Any], values: Dict[str, Any], expand, log_path: Path,
              env: Dict[str, str], rng: random.Random, proxy: Optional[FaultProxy],
              timeout: float) -> Dict[str, Any]:
    """One repetition of one fault against one tool. Returns the metrics and a note."""
    dag = json.loads((Path(values['work']) / 'dag.json').read_text())
    names = dag['order']
    expect = len(names)
    m: Dict[str, Any] = {}
    note = ''
    if not slurm.wait_empty(timeout=120):
        return {'note': 'this user still had jobs queued after 2 minutes'}
    time.sleep(1 - (time.time() % 1) + 0.01)
    start = time.time()
    # the fault strikes at a random moment in [fault_after, fault_within] seconds, which
    # should be while the tool is submitting (after it has started up)
    after = float(values.get('fault_after') or 0.05)
    window = max(after, float(values.get('fault_within') or 2.0))
    when = rng.uniform(after, window)

    with open(log_path, 'w') as log:
        cmd = expand(tool['start'], values)
        log.write(f'# fault {fault}, at {when:.2f} s\n$ {cmd}\n')
        log.flush()
        if proxy is not None:
            proxy.reset()
            if fault == 'lost-answer':
                proxy.drop_submits = {rng.randint(1, expect)}
        p = subprocess.Popen(cmd, shell=True, stdout=log, stderr=subprocess.STDOUT,
                             cwd=values['work'], env=env, start_new_session=True,
                             executable='/bin/bash')
        t0 = time.monotonic()
        if fault in ('kill-client', 'restd-down', 'ctld-restart'):
            try:
                p.wait(timeout=when)
                note = 'finished before the fault'
            except subprocess.TimeoutExpired:
                if fault == 'kill-client':
                    os.killpg(p.pid, signal.SIGKILL)
                elif fault == 'restd-down':
                    proxy.refuse_until = time.monotonic() + float(values.get('down_s') or 30)
                else:
                    subprocess.run(expand(values['ctld_restart'], values), shell=True,
                                   stdout=log, stderr=subprocess.STDOUT, executable='/bin/bash')
                log.write(f'\n# fault injected at {time.monotonic() - t0:.2f} s\n')
                log.flush()
        try:
            rc = p.wait(timeout=max(1.0, timeout - (time.monotonic() - t0)))
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            rc = p.wait()
            note = note or 'timed out'
        m['exit_code'] = rc
        if proxy is not None:
            m['answers_dropped'] = proxy.dropped
            proxy.reset()

        # let what Slurm has finish, then recover if anything is missing
        jobs = wait_settled(start, timeout)
        done = {j['name'] for j in jobs if j['state'] == 'COMPLETED'}
        m['needed_retry'] = 0
        if not set(names) <= done:
            recover = tool.get('recover')
            if recover:
                m['needed_retry'] = 1
                rrc = _run(expand(recover, values), values['work'], env, log, timeout)
                log.write(f'# recover exited {rrc}\n')
                jobs = wait_settled(start, timeout)
            else:
                log.write('# this tool has no recover command\n')

    by_name: Dict[str, List[dict]] = defaultdict(list)
    for j in jobs:
        by_name[j['name']].append(j)
    ran = Counter(j['name'] for j in jobs if j['state'] == 'COMPLETED')
    m['duplicates'] = sum(c - 1 for n, c in ran.items() if n in names and c > 1)
    m['submitted_twice'] = sum(1 for n in names if len(by_name.get(n, [])) > 1)
    completed = {n for n in names if ran.get(n)}
    m['missing'] = expect - len(completed)
    m['recovered'] = int(m['missing'] == 0)
    m['jobs_seen'] = len(jobs)

    if tool.get('catena'):
        ids = set()
        states = {}
        for run_id in (values['token'], f"{values['token']}-retry"):
            rec = catena_record(run_id)
            for j in (rec or {}).get('jobs', []):
                if j.get('jobid'):
                    ids.add(str(j['jobid']))
                    states[j['name']] = j.get('state')
        m['orphans'] = sum(1 for j in jobs if str(j['id']) not in ids)
        m['recorded'] = int(catena_record(values['token']) is not None)
    slurm.cancel([j['id'] for j in jobs if j['state'] not in FINAL])
    m['note'] = note
    return m
