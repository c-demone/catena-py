# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E5's probes: how quickly catena answers while a large array runs, and whether its
view of every task agrees with Slurm's at the end.

    catena-bench probe --run e5-big --every 10 --calls run,graph,show --out $RUN

times, every `--every` seconds, `catena show RUN` and, with a server, `GET /runs/{id}`
(the run with its graph) and `GET /runs/{id}/timeline`. A run step with `probe_every`
set does the same alongside each catena run, and records every timing.

compare_states() reads the run as catena recorded it, after `catena status` has asked
the cluster once, and counts tasks whose state differs from sacct's (must be 0).
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


def _server(values: Dict[str, Any]) -> tuple:
    """(base URL, token) of the catena serve to probe: from the values (`server`,
    `server_token`), else the running server's own ~/.catena/serve.json."""
    url, token = values.get('server'), values.get('server_token')
    if url:
        return str(url).rstrip('/'), token
    home = Path(os.environ.get('CATENA_HOME') or Path.home() / '.catena')
    try:
        info = json.loads((home / 'serve.json').read_text())
        return str(info.get('url') or f"http://127.0.0.1:{info['port']}").rstrip('/'), \
            info.get('token')
    except (OSError, ValueError, KeyError):
        return None, None


def _time_cmd(cmd: List[str]) -> Optional[float]:
    t = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return time.monotonic() - t if p.returncode == 0 else None


def _time_get(url: str, token: Optional[str]) -> Optional[float]:
    import urllib.request
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'} if token
                                 else {})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read()
            ok = 200 <= r.status < 300
    except Exception:
        return None
    return time.monotonic() - t if ok else None


def probe_run(run_id: str, every: float, stop: threading.Event,
              calls=('show', 'run', 'graph'), values: Optional[Dict[str, Any]] = None
              ) -> Dict[str, List[float]]:
    """Time the calls every `every` seconds until `stop` is set. Calls that fail are
    left out (a run catena hasn't recorded yet can't be shown)."""
    out: Dict[str, List[float]] = {'show_s': [], 'api_run_s': [], 'api_graph_s': []}
    url, token = _server(values or {})
    while not stop.wait(every):
        if 'show' in calls:
            v = _time_cmd(['catena', 'show', run_id])
            if v is not None:
                out['show_s'].append(v)
        if url and 'run' in calls:
            v = _time_get(f'{url}/api/v1/runs/{run_id}', token)
            if v is not None:
                out['api_run_s'].append(v)
        if url and 'graph' in calls:
            v = _time_get(f'{url}/api/v1/runs/{run_id}/timeline', token)
            if v is not None:
                out['api_graph_s'].append(v)
    return {k: v for k, v in out.items() if v}


def prober(tool: dict, values: Dict[str, Any], dry_run: bool = False
           ) -> Optional[Callable[[threading.Event], Dict[str, List[float]]]]:
    """The probe to run alongside one run of a tool, if the tool is catena."""
    if dry_run or not tool.get('catena'):
        return None
    every = float(values.get('probe_every') or 10)
    return lambda stop: probe_run(str(values['token']), every, stop, values=values)


def compare_states(run_id: str, tasks: List[dict]) -> Dict[str, Any]:
    """Tasks whose final state in catena's run store differs from sacct's, after one
    `catena status` (which asks the cluster). Returns {'mismatches': n} or {}."""
    subprocess.run(['catena', 'status', run_id], capture_output=True, timeout=300)
    from .faults import catena_record
    rec = catena_record(run_id)
    if rec is None:
        return {}
    by_task = {}
    for t in tasks:
        jid, _, index = str(t['id']).partition('_')
        by_task[index or '0'] = t['state']
    mismatches = 0
    seen = 0
    for job in rec.get('jobs', []):
        for t in job.get('tasks') or []:
            seen += 1
            if by_task.get(str(t.get('index'))) != t.get('state'):
                mismatches += 1
        if not job.get('tasks') and job.get('state'):
            seen += 1
            states = set(by_task.values())
            if len(states) == 1 and job['state'] not in states:
                mismatches += 1
    return {'mismatches': mismatches + max(len(by_task) - seen, 0)}
