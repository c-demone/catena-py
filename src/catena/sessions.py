# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
code-server sessions on the cluster: a Slurm job running code-server next to
the data, for when working on your own machine isn't enough.

    s = start_session('hpc', folder='/home/chris/project', hours=4)
    s = get_session(s['id'])            # state, node, port
    url = connect(s['id'])              # http://node:port, or a local ssh tunnel
    stop_session(s['id'])

The cluster needs `code-server` on PATH in a login shell (or a module that
provides it, passed as `modules`). The port is 20000 + (Slurm job id % 20000),
so catena knows it without reading anything back from the node. Access is
protected by a random password, returned when the session starts and kept in
the OS keychain where there is one.
"""
from __future__ import annotations

import secrets
import time
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from .executors import FINAL_STATES, executor_for
from .lib import credentials
from .store import open_store

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id        TEXT PRIMARY KEY,
    cluster   TEXT,
    job_id    TEXT,
    port      INTEGER,
    folder    TEXT,
    created   REAL,
    state     TEXT
);
"""

SCRIPT = """#!/bin/bash
# code-server session {id}, started by catena
PORT=$((20000 + SLURM_JOB_ID % 20000))
export PASSWORD="$CATENA_SESSION_PASSWORD"
unset CATENA_SESSION_PASSWORD
echo "catena: code-server on $(hostname):$PORT"
exec code-server --bind-addr "0.0.0.0:$PORT" --auth password \\
    --disable-telemetry --disable-update-check {folder}
"""

_passwords: Dict[str, str] = {}       # fallback when there's no keychain
_tunnels: Dict[str, Any] = {}


def port_for(job_id) -> int:
    return 20000 + int(job_id) % 20000


def _db():
    store = open_store()
    store._db.executescript(SCHEMA)
    return store._db


def _row(row) -> Dict[str, Any]:
    return dict(row) if row else None


def start_session(cluster: str, folder: Optional[str] = None, partition: Optional[str] = None,
                  cpus: int = 2, memory: str = '4G', hours: float = 4,
                  modules: Optional[List[str]] = None, account: Optional[str] = None) -> Dict[str, Any]:
    import shlex
    from .jobs.slurm import SlurmJob
    from .lib.slurmrest import load_profile

    profile = load_profile(cluster)
    remote = bool(getattr(profile, 'work_dir', None))
    sid = uuid.uuid4().hex[:8]
    password = secrets.token_urlsafe(18)
    folder = folder or getattr(profile, 'work_dir', None)
    script = SCRIPT.format(id=sid, folder=shlex.quote(folder) if folder else '"$HOME"')

    opts: Dict[str, Any] = {'cpus_per_task': cpus, 'memory_per_node': memory,
                            'time_limit': max(1, int(hours * 60))}
    if partition:
        opts['partition'] = partition
    if account:
        opts['account'] = account
    if remote:
        log_dir = (getattr(profile, 'log_dir', None) or profile.work_dir).rstrip('/')
        opts.update(current_directory=profile.work_dir,
                    standard_out=f'{log_dir}/code-server-{sid}.%j.out',
                    standard_error=f'{log_dir}/code-server-{sid}.%j.out')

    import tempfile, os
    with tempfile.NamedTemporaryFile('w', suffix='.sh', delete=False) as f:
        f.write(script)
    try:
        job = SlurmJob(name=f'code-server-{sid}', profile=cluster, job_script=f.name,
                       env_modules=modules or None, remote=remote,
                       env_extra={'CATENA_SESSION_PASSWORD': password}, **opts)
        job.submit()
        job_id = job.jobid
    finally:
        os.unlink(f.name)

    try:
        credentials.keychain_set(f'session-{sid}', password)
    except credentials.CredentialError:
        _passwords[sid] = password
    db = _db()
    db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
               (sid, cluster, str(job_id), port_for(job_id), folder, time.time(), 'PENDING'))
    db.commit()
    return {**get_session(sid), 'password': password}


def password_for(sid: str) -> Optional[str]:
    return _passwords.get(sid) or credentials.keychain_get(f'session-{sid}')


def get_session(sid: str, refresh: bool = True) -> Optional[Dict[str, Any]]:
    db = _db()
    s = _row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
    if s is None:
        return None
    if refresh and s['state'] not in FINAL_STATES:
        ex = executor_for(s['cluster'])
        details = ex.details(s['job_id'])
        state = (details.state if details else None) or ex.state(s['job_id']) or s['state']
        s.update(state=state, node=details.nodes if details else None)
        db.execute("UPDATE sessions SET state=? WHERE id=?", (state, sid))
        db.commit()
    s.setdefault('node', None)
    s['url'] = f"http://{s['node']}:{s['port']}" if s.get('node') and s['state'] == 'RUNNING' else None
    s['tunnel'] = _tunnels[sid].root() if sid in _tunnels else None
    return s


def list_sessions(refresh: bool = True) -> List[Dict[str, Any]]:
    db = _db()
    ids = [r['id'] for r in db.execute("SELECT id FROM sessions ORDER BY created DESC")]
    return [get_session(i, refresh) for i in ids]


def connect(sid: str) -> str:
    """
    A URL that reaches the session from here: the node directly when this
    machine is on the cluster's network (on-cluster profiles), else an ssh
    tunnel through the profile's ssh_files / ssh_tunnel target.
    """
    from .lib.connection import Endpoint
    from .lib.slurmrest import load_profile
    s = get_session(sid)
    if s is None:
        raise LookupError(f"no session {sid}")
    if s['state'] != 'RUNNING' or not s.get('node'):
        raise RuntimeError(f"session {sid} is {s['state']}, not running yet")
    profile = load_profile(s['cluster'])
    target = getattr(profile, 'ssh_files', None) or getattr(profile, 'ssh_tunnel', None)
    if not getattr(profile, 'work_dir', None):
        return s['url']
    if not target:
        raise RuntimeError(f"session {sid} runs on {s['node']}:{s['port']}; to reach it from "
                           f"here set ssh_files (you@login-node) in the '{s['cluster']}' profile")
    if sid not in _tunnels:
        _tunnels[sid] = Endpoint(f'session-{sid}', SimpleNamespace(
            api_host=s['node'], api_port=s['port'], api_proto='http',
            ssh_tunnel=target, tls_verify=True))
    return _tunnels[sid].root()


def stop_session(sid: str) -> Dict[str, Any]:
    s = get_session(sid, refresh=False)
    if s is None:
        raise LookupError(f"no session {sid}")
    if s['state'] not in FINAL_STATES:
        executor_for(s['cluster']).cancel(s['job_id'])
    if sid in _tunnels:
        _tunnels.pop(sid).close()
    db = _db()
    db.execute("UPDATE sessions SET state='CANCELLED' WHERE id=?", (sid,))
    db.commit()
    credentials.keychain_delete(f'session-{sid}')
    _passwords.pop(sid, None)
    return get_session(sid, refresh=False)
