# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The local executor: jobs run on this machine instead of a cluster.

    catena run pipeline.yml --cluster local

Each job gets a small supervisor process, started detached so the run carries on
after `catena run` returns, just as on Slurm. The supervisor waits for the job's
dependencies (afterok, afterany, afternotok, after), runs the same bash driver a
cluster job gets (Lux outputs, events, retries, timeouts, arrays, containers) and
records the outcome. Everything lives in $CATENA_HOME/local/<job id>/:

    spec.json     what to run: driver, environment, folder, logs, dependencies, array
    driver.sh     the job driver
    state.json    written by the supervisor: state, times, exit code, usage, tasks

Job ids look like 'local-3f9a1c2b'. Needs Linux or macOS (bash and process groups).
"""
from __future__ import annotations

import getpass
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import (FINAL_STATES, Executor, JobDetails, NodeUsage, Usage, array_state,
                   expand_log_path)

PREFIX = 'local-'


def registry() -> Path:
    from ..store import catena_home
    return catena_home() / 'local'


def job_dir(job_id: str) -> Path:
    job_id = str(job_id)
    if not job_id.startswith(PREFIX) or '/' in job_id or '..' in job_id:
        raise ValueError(f"not a local job id: {job_id!r}")
    return registry() / job_id


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}')
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_state(job_id: str) -> Optional[Dict[str, Any]]:
    """The supervisor's record of a job; a supervisor that died is reported FAILED."""
    folder = job_dir(job_id)
    state = _read_json(folder / 'state.json')
    if state is None:
        return None
    pid = state.get('pid')
    if pid is None:
        try:
            pid = int((folder / 'pid').read_text())
        except (OSError, ValueError):
            # just submitted: the supervisor hasn't written anything yet
            if time.time() - (state.get('submit_time') or 0) < 30:
                return state
    if state.get('state') not in FINAL_STATES and not _alive(pid):
        state.update(state='FAILED', reason='the local supervisor stopped (machine restarted?)')
    return state


class LocalExecutor(Executor):
    """Runs and observes jobs on this machine."""

    def submit(self, spec: Dict[str, Any]) -> str:
        """Start a supervisor for one job and return its id. `spec`: name, driver (the
        script text), env, cwd, stdout, stderr (%j %A %a allowed), dependencies
        ({type: [job ids]}), array (task ids or None), parallel (max tasks at once)."""
        if os.name == 'nt':
            raise NotImplementedError("the local executor needs Linux or macOS "
                                      "(on Windows, run catena inside WSL)")
        job_id = PREFIX + uuid.uuid4().hex[:8]
        folder = job_dir(job_id)
        folder.mkdir(parents=True)
        os.chmod(folder, 0o700)                       # the environment may hold secrets
        driver = folder / 'driver.sh'
        driver.write_text(spec['driver'])
        driver.chmod(0o700)
        data = {k: v for k, v in spec.items() if k != 'driver'}
        data['job_id'] = job_id
        _write_json(folder / 'spec.json', data)
        _write_json(folder / 'state.json', {'state': 'PENDING', 'submit_time': time.time()})
        proc = subprocess.Popen([sys.executable, '-m', 'catena.executors.local', str(folder)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=open(folder / 'supervisor.log', 'w'),
                                start_new_session=True, close_fds=True)
        (folder / 'pid').write_text(str(proc.pid))   # state.json is the supervisor's
        # reap it when it ends, so a long-lived process (catena serve) keeps no zombies
        threading.Thread(target=proc.wait, name=f'reap-{job_id}', daemon=True).start()
        return job_id

    def state(self, job_id) -> Optional[str]:
        s = read_state(job_id)
        return s.get('state') if s else None

    def details(self, job_id) -> Optional[JobDetails]:
        s = read_state(job_id)
        spec = _read_json(job_dir(job_id) / 'spec.json')
        if s is None or spec is None:
            return None
        u = s.get('usage') or {}
        tasks = s.get('tasks')
        stdout = expand_log_path(spec.get('stdout'), job_id, spec.get('name'),
                                 array_job=job_id)
        stderr = expand_log_path(spec.get('stderr'), job_id, spec.get('name'),
                                 array_job=job_id)
        return JobDetails(
            job_id=job_id, name=spec.get('name'), state=s.get('state'),
            reason=s.get('reason'), partition='local', nodes=socket.gethostname(),
            submit_time=s.get('submit_time'), start_time=s.get('start_time'),
            end_time=s.get('end_time'), exit_code=s.get('exit_code'),
            cpus=os.cpu_count(), stdout=stdout, stderr=stderr,
            working_directory=spec.get('cwd'), user=getpass.getuser(),
            usage=Usage(cpu_seconds=u.get('cpu_seconds'),
                        peak_memory_mb=u.get('peak_memory_mb'),
                        elapsed_seconds=u.get('elapsed_seconds')) if u else None,
            array_tasks=tasks, source='scheduler')

    def accounting(self, job_id) -> Optional[JobDetails]:
        """The local executor measures usage itself: same as details once finished."""
        d = self.details(job_id)
        return d if d is not None and d.state in FINAL_STATES else None

    def cancel(self, job_id) -> None:
        s = read_state(job_id)
        if not s or s.get('state') in FINAL_STATES:
            return
        pid = s.get('pid')
        if pid is None:
            try:
                pid = int((job_dir(job_id) / 'pid').read_text())
            except (OSError, ValueError):
                pid = None
        try:
            if pid:
                os.killpg(pid, signal.SIGTERM)        # the supervisor and its job
        except (ProcessLookupError, PermissionError):
            pass
        # a supervisor that died before handling it still ends up CANCELLED
        deadline = time.time() + 5
        while time.time() < deadline:
            s = read_state(job_id) or {}
            if s.get('state') in FINAL_STATES:
                return
            time.sleep(0.1)
        s.update(state='CANCELLED', end_time=time.time())
        _write_json(job_dir(job_id) / 'state.json', s)

    def nodes(self, partition: Optional[str] = None) -> List[NodeUsage]:
        load = os.getloadavg()[0] if hasattr(os, 'getloadavg') else None
        return [NodeUsage(name=socket.gethostname(), state='IDLE', partitions=['local'],
                          cpus=os.cpu_count(), cpu_load=load)]


# ---------- the supervisor (python -m catena.executors.local <folder>) ----------

def _usage(rusage) -> Dict[str, float]:
    peak = rusage.ru_maxrss / (1024 * 1024 if sys.platform == 'darwin' else 1024)
    return {'cpu_seconds': rusage.ru_utime + rusage.ru_stime, 'peak_memory_mb': peak}


class Supervisor:

    def __init__(self, folder: Path):
        self.folder = folder
        self.spec = json.loads((folder / 'spec.json').read_text())
        self.job_id = self.spec['job_id']
        self.state = _read_json(folder / 'state.json') or {}
        self.state['pid'] = os.getpid()
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.children: List[int] = []

    def save(self, **changes) -> None:
        with self.lock:
            self.state.update(changes)
            _write_json(self.folder / 'state.json', self.state)

    def on_term(self, *_):
        self.cancelled.set()
        for pid in list(self.children):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    # dependencies, as Slurm reads them
    def ready(self) -> Optional[str]:
        """None to start now, 'wait', or the reason the job can never start."""
        for kind, ids in (self.spec.get('dependencies') or {}).items():
            states = [LocalExecutor().state(i) for i in ids]
            if kind == 'after':
                if any(s in (None, 'PENDING') for s in states):
                    return 'wait'
            elif kind in ('afterok', 'afterany', 'afternotok'):
                if any(s not in FINAL_STATES for s in states):
                    return 'wait'
                if kind == 'afterok' and any(s != 'COMPLETED' for s in states):
                    return 'DependencyNeverSatisfied'
                if kind == 'afternotok' and all(s == 'COMPLETED' for s in states):
                    return 'DependencyNeverSatisfied'
        return None

    def run_task(self, index: Optional[int]) -> Dict[str, Any]:
        spec = self.spec
        env = dict(spec['env'])
        if index is not None:
            env['CATENA_ARRAY_INDEX'] = str(index)
        out = expand_log_path(spec['stdout'], self.job_id, spec['name'],
                              array_job=self.job_id, task=index)
        err = expand_log_path(spec['stderr'], self.job_id, spec['name'],
                              array_job=self.job_id, task=index)
        for p in (out, err):
            Path(p).parent.mkdir(parents=True, exist_ok=True)
        started = time.time()
        if self.cancelled.is_set():
            return {'index': index, 'state': 'CANCELLED', 'exit_code': None,
                    'start_time': None, 'end_time': None}
        with open(out, 'a') as fo, open(err, 'a') as fe:
            proc = subprocess.Popen(['bash', str(self.folder / 'driver.sh')], env=env,
                                    cwd=spec.get('cwd') or None, stdin=subprocess.DEVNULL,
                                    stdout=fo, stderr=fe)
            self.children.append(proc.pid)
            _, status, rusage = os.wait4(proc.pid, 0)
            self.children.remove(proc.pid)
        code = os.waitstatus_to_exitcode(status)
        if self.cancelled.is_set():
            state = 'CANCELLED'
        else:
            state = 'COMPLETED' if code == 0 else 'TIMEOUT' if code == 124 else 'FAILED'
        return {'index': index, 'state': state, 'exit_code': code if code >= 0 else None,
                'job_id': self.job_id, 'nodes': socket.gethostname(),
                'start_time': started, 'end_time': time.time(), **_usage(rusage)}

    def main(self) -> int:
        signal.signal(signal.SIGTERM, self.on_term)
        signal.signal(signal.SIGINT, self.on_term)
        self.save()
        while True:
            if self.cancelled.is_set():
                self.save(state='CANCELLED', end_time=time.time())
                return 0
            why = self.ready()
            if why is None:
                break
            if why != 'wait':
                self.save(state='SKIPPED', reason=why, end_time=time.time())
                return 0
            time.sleep(0.5)
        start = time.time()
        array = self.spec.get('array')
        self.save(state='RUNNING', start_time=start)
        if array is None:
            results = [self.run_task(None)]
            r = results[0]
            final = r['state']
        else:
            tasks: Dict[int, Dict[str, Any]] = {i: {'index': i, 'state': 'PENDING',
                                                    'exit_code': None} for i in array}

            def one(i):
                tasks[i] = {'index': i, 'state': 'RUNNING', 'exit_code': None,
                            'start_time': time.time()}
                self.save(tasks=[tasks[k] for k in sorted(tasks)])
                tasks[i] = self.run_task(i)
                self.save(tasks=[tasks[k] for k in sorted(tasks)])

            self.save(tasks=[tasks[k] for k in sorted(tasks)])
            workers = self.spec.get('parallel') or min(len(array), os.cpu_count() or 1)
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                list(pool.map(one, array))
            results = [tasks[k] for k in sorted(tasks)]
            final = 'CANCELLED' if self.cancelled.is_set() else \
                array_state([t['state'] for t in results])
        codes = [t.get('exit_code') for t in results if t.get('exit_code') is not None]
        cpu = [t['cpu_seconds'] for t in results if t.get('cpu_seconds') is not None]
        peak = [t['peak_memory_mb'] for t in results if t.get('peak_memory_mb') is not None]
        end = time.time()
        self.save(state=final, end_time=end,
                  exit_code=next((c for c in codes if c), 0 if codes else None),
                  usage={'cpu_seconds': sum(cpu) if cpu else None,
                         'peak_memory_mb': max(peak) if peak else None,
                         'elapsed_seconds': end - start},
                  **({'tasks': [{k: t.get(k) for k in ('index', 'state', 'exit_code', 'job_id',
                                                       'nodes', 'start_time', 'end_time')}
                                for t in results]} if array is not None else {}))
        return 0


if __name__ == '__main__':
    sys.exit(Supervisor(Path(sys.argv[1])).main())
