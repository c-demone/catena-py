# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""What the harness asks Slurm directly, with Slurm's own command-line tools.

The harness never goes through catena to learn what Slurm did: catena is the thing under
test, so the answers come from `sacct`, `squeue`, `scontrol` and `sdiag`, the same way a
person checking catena's work would look.
"""
from __future__ import annotations

import getpass
import json
import re
import shutil
import subprocess
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _run(args: List[str], timeout: float = 60) -> str:
    """Run a Slurm command and return its stdout ('' when it isn't there or fails)."""
    if not have(args[0]):
        return ''
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return p.stdout if p.returncode == 0 else ''


def user() -> str:
    return getpass.getuser()


# ── the cluster, for manifest.json ──────────────────────────────────────────────

SETTINGS = ('MaxJobCount', 'MaxArraySize', 'SchedulerParameters', 'SelectType',
            'AccountingStorageType', 'SlurmctldParameters', 'PriorityType')


def config() -> Dict[str, str]:
    """`scontrol show config` as a dict (empty when there is no Slurm here)."""
    out = {}
    for line in _run(['scontrol', 'show', 'config']).splitlines():
        key, sep, value = line.partition('=')
        if sep:
            out[key.strip()] = value.strip()
    return out


def version() -> Optional[str]:
    """'25.11.0' from `scontrol --version` ('slurm 25.11.0')."""
    m = re.search(r'(\d+\.\d+(?:\.\d+)?)', _run(['scontrol', '--version']))
    return m.group(1) if m else None


def nodes() -> List[dict]:
    """Each node's name, CPUs, memory (MB) and state."""
    out = []
    for line in _run(['sinfo', '-h', '-N', '-o', '%N|%c|%m|%T']).splitlines():
        parts = line.strip().split('|')
        if len(parts) == 4:
            name, cpus, mem, state = parts
            out.append({'name': name, 'cpus': _int(cpus), 'memory_mb': _int(mem),
                        'state': state})
    # sinfo -N lists a node once per partition it is in
    seen, unique = set(), []
    for n in out:
        if n['name'] not in seen:
            seen.add(n['name'])
            unique.append(n)
    return unique


def _int(s: str) -> Optional[int]:
    try:
        return int(re.sub(r'\D', '', s))
    except ValueError:
        return None


# ── jobs ────────────────────────────────────────────────────────────────────────

def _slurm_time(t: float) -> str:
    """Seconds since the epoch -> sacct's local-time format."""
    return datetime.fromtimestamp(t).strftime('%Y-%m-%dT%H:%M:%S')


def _parse_time(s: str) -> Optional[float]:
    try:
        return datetime.strptime(s, '%Y-%m-%dT%H:%M:%S').timestamp()
    except ValueError:
        return None


def jobs_since(start: float, who: Optional[str] = None) -> List[dict]:
    """Every job this user submitted at or after `start` (a time.time()), from sacct and
    squeue together: sacct can lag a second behind a submission, squeue forgets a job as
    soon as it ends, and between them nothing is missed.

    Each job: {'id', 'name', 'state', 'submit'}. Array tasks count once (sacct -X).
    """
    who = who or user()
    jobs: Dict[str, dict] = {}
    floor = int(start)                   # sacct's times have one-second resolution
    out = _run(['sacct', '-X', '-n', '-P', '-u', who, '-S', _slurm_time(floor - 1),
                '-o', 'JobIDRaw,JobName,State,Submit'])
    for line in out.splitlines():
        parts = line.split('|')
        if len(parts) < 4:
            continue
        jid, name, state, submit = parts[:4]
        t = _parse_time(submit)
        if t is not None and t >= floor and not name.startswith(LOAD):
            jobs[jid] = {'id': jid, 'name': name, 'state': state.split()[0], 'submit': t}
    out = _run(['squeue', '-h', '-u', who, '-o', '%i|%j|%T|%V'])
    for line in out.splitlines():
        parts = line.split('|')
        if len(parts) < 4:
            continue
        jid, name, state, submit = parts[:4]
        jid = jid.split('_')[0]          # an array's pending tasks show as 123_[1-10]
        t = _parse_time(submit)
        if t is not None and t >= floor and jid not in jobs and not name.startswith(LOAD):
            jobs[jid] = {'id': jid, 'name': name, 'state': state, 'submit': t}
    return list(jobs.values())


LOAD = 'cbload'    # job-name prefix of background load (catena-bench load)


def tasks_since(start: float, who: Optional[str] = None) -> List[dict]:
    """Every task (an array's tasks one by one, a plain job as one) this user submitted
    at or after `start`: from `squeue -r` (one line per pending or running task) and
    `sacct -X` (started and finished tasks; a still-pending range like 123_[5-99] is
    left to squeue). Each: {'id', 'name', 'state', 'submit', 'start', 'end'}, times in
    seconds since the epoch or None. Background load is left out."""
    who = who or user()
    floor = int(start)
    tasks: Dict[str, dict] = {}
    out = _run(['sacct', '-X', '-n', '-P', '-u', who, '-S', _slurm_time(floor - 1),
                '-o', 'JobID,JobName,State,Submit,Start,End'])
    for line in out.splitlines():
        parts = line.split('|')
        if len(parts) < 6 or '[' in parts[0]:
            continue
        jid, name, state, submit, begin, end = parts[:6]
        t = _parse_time(submit)
        if t is None or t < floor or name.startswith(LOAD):
            continue
        tasks[jid] = {'id': jid, 'name': name, 'state': state.split()[0], 'submit': t,
                      'start': _parse_time(begin), 'end': _parse_time(end)}
    out = _run(['squeue', '-r', '-h', '-u', who, '-o', '%i|%j|%T|%V'])
    for line in out.splitlines():
        parts = line.split('|')
        if len(parts) < 4:
            continue
        jid, name, state, submit = parts[:4]
        t = _parse_time(submit)
        if t is None or t < floor or name.startswith(LOAD) or jid in tasks:
            continue
        tasks[jid] = {'id': jid, 'name': name, 'state': state, 'submit': t,
                      'start': None, 'end': None}
    return list(tasks.values())


def queue_size(who: Optional[str] = None) -> int:
    """Jobs this user has pending or running, leaving out background load."""
    out = _run(['squeue', '-h', '-u', who or user(), '-o', '%i|%j'])
    return len([line for line in out.splitlines()
                if line.strip() and not line.split('|', 1)[-1].startswith(LOAD)])


def add_load(pending: int, partition: Optional[str] = None) -> int:
    """Submit `pending` held jobs as background load (E2: "real queues are never empty").
    They never run (held), they're left out of every count, and `remove_load` cancels
    them. Returns how many were accepted."""
    args = ['sbatch', '--hold', '--parsable', '-o', '/dev/null', '-e', '/dev/null', '-t', '1',
            '--wrap', 'true']
    if partition:
        args[1:1] = ['-p', partition]
    n = 0
    for i in range(pending):
        p = subprocess.run(args[:1] + ['-J', f'{LOAD}_{i:05d}'] + args[1:],
                           capture_output=True, text=True)
        n += p.returncode == 0
    return n


def remove_load(who: Optional[str] = None) -> None:
    out = _run(['squeue', '-h', '-u', who or user(), '-o', '%i|%j'])
    cancel([line.split('|')[0] for line in out.splitlines()
            if '|' in line and line.split('|', 1)[1].startswith(LOAD)])


def cancel(job_ids: List[str]) -> None:
    """Cancel these jobs (a run's own, found by jobs_since). The harness never cancels
    jobs it didn't see its tools submit."""
    ids = sorted({str(j) for j in job_ids})
    for i in range(0, len(ids), 500):            # keep the command line short
        if have('scancel'):
            subprocess.run(['scancel', *ids[i:i + 500]], capture_output=True)


def wait_empty(who: Optional[str] = None, timeout: float = 120) -> bool:
    """Wait until this user has nothing in the queue. True if it emptied in time."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if queue_size(who) == 0:
            return True
        time.sleep(0.5)
    return False


# ── the scheduler's counters ────────────────────────────────────────────────────

def sdiag() -> Optional[dict]:
    """The scheduler's statistics: `sdiag --json` where Slurm has it (23.02 and later),
    else the text form, reduced to RPC counts by message type and by user.

    Returns {'rpc_by_type': {type: count}, 'rpc_by_user': {user: count},
             'server_thread_count': n, 'agent_queue_size': n} or None.
    """
    raw = _run(['sdiag', '--json'])
    if raw:
        try:
            data = json.loads(raw)
            stats = data.get('statistics', data)
            by_type = {r.get('message_type') or r.get('type_id'): r.get('count', 0)
                       for r in stats.get('rpcs_by_message_type', []) or []}
            by_user = {r.get('user') or r.get('user_id'): r.get('count', 0)
                       for r in stats.get('rpcs_by_user', []) or []}
            return {'rpc_by_type': {str(k): int(v) for k, v in by_type.items()},
                    'rpc_by_user': {str(k): int(v) for k, v in by_user.items()},
                    'server_thread_count': stats.get('server_thread_count'),
                    'agent_queue_size': stats.get('agent_queue_size')}
        except (ValueError, AttributeError, TypeError):
            pass
    text = _run(['sdiag'])
    return parse_sdiag_text(text) if text else None


def parse_sdiag_text(text: str) -> dict:
    """The two RPC tables of plain `sdiag` output."""
    by_type: Dict[str, int] = {}
    by_user: Dict[str, int] = {}
    section = None
    threads = queue = None
    for line in text.splitlines():
        if 'Remote Procedure Call statistics by message type' in line:
            section = by_type
            continue
        if 'Remote Procedure Call statistics by user' in line:
            section = by_user
            continue
        if line.strip().startswith('Pending RPC statistics'):
            section = None
            continue
        m = re.match(r'\s*Server thread count:\s*(\d+)', line)
        if m:
            threads = int(m.group(1))
        m = re.match(r'\s*Agent queue size:\s*(\d+)', line)
        if m:
            queue = int(m.group(1))
        if section is not None:
            m = re.match(r'\s*(\S+)\s*\(\s*\d+\)\s*count:(\d+)', line)
            if m:
                section[m.group(1)] = int(m.group(2))
    return {'rpc_by_type': by_type, 'rpc_by_user': by_user,
            'server_thread_count': threads, 'agent_queue_size': queue}


def rpc_delta(before: Optional[dict], after: Optional[dict], who: Optional[str] = None
              ) -> Tuple[Optional[int], Optional[int]]:
    """(all RPCs, this user's RPCs) between two sdiag readings. Counters can reset
    (`sdiag --reset`, a controller restart): a negative difference counts as unknown."""
    if not before or not after:
        return None, None
    total = sum(after['rpc_by_type'].values()) - sum(before['rpc_by_type'].values())
    who = who or user()
    mine = after['rpc_by_user'].get(who, 0) - before['rpc_by_user'].get(who, 0)
    return (total if total >= 0 else None), (mine if mine >= 0 else None)
