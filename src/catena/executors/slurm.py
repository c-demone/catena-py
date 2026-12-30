# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Slurm through slurmrestd. Job details come from slurmctld while it still knows
the job (finished jobs are forgotten after MinJobAge, 5 minutes by default) and
from the accounting database (slurmdbd) after that, if the cluster has one.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import requests

from ..lib.slurmrest import SlurmREST, read_json
from .base import (Executor, JobDetails, NodeUsage, Usage, array_state, expand_log_path,
                   FINAL_STATES)


def number(value) -> Optional[float]:
    """A plain number, or one of slurmrestd's {"set", "infinite", "number"} values."""
    if isinstance(value, dict):
        if not value.get('set', True) or value.get('infinite'):
            return None
        value = value.get('number')
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value) -> Optional[int]:
    n = number(value)
    return None if n is None else int(n)


def _time(value) -> Optional[float]:
    n = number(value)
    return n if n else None          # 0 means "not yet"


def _first(value):
    return value[0] if isinstance(value, list) and value else (value or None)


def _seconds(value) -> float:
    if isinstance(value, dict):
        return float(value.get('seconds') or 0) + float(value.get('microseconds') or 0) / 1e6
    return float(number(value) or 0)


def _exit(exit_code) -> tuple:
    """(return code, signal name) from either API shape ('0:0' strings or objects)."""
    if isinstance(exit_code, dict):
        rc = _int(exit_code.get('return_code'))
        sig = (exit_code.get('signal') or {})
        name = (sig.get('name') or None) if isinstance(sig, dict) else None
        return rc, name
    if isinstance(exit_code, str) and ':' in exit_code:
        rc, sig = exit_code.split(':', 1)
        return int(rc), (None if sig == '0' else sig)
    return _int(exit_code), None


def array_job_id(job: Dict[str, Any]) -> Optional[int]:
    """The array's job id when this record is (part of) a job array, else None."""
    return _int(job.get('array_job_id')) or None


def expand_tasks(text: Optional[str]) -> List[int]:
    """Task ids of an unexpanded pending record: '2-9%2', '1,3,5-7', '0-15:4'."""
    if not text:
        return []
    out: List[int] = []
    for part in str(text).split('%')[0].split(','):
        span, _, step = part.partition(':')
        start, _, end = span.partition('-')
        try:
            out.extend(range(int(start), int(end or start) + 1, int(step or 1)))
        except ValueError:
            continue
    return out


def parse_tasks(jobs: List[Dict[str, Any]], accounting: bool = False) -> List[Dict[str, Any]]:
    """One entry per array task, from slurmctld's or the accounting API's records."""
    tasks: Dict[int, Dict[str, Any]] = {}
    for job in jobs:
        d = parse_accounting(job) if accounting else parse_job(job)
        index = _int(job.get('array_task_id'))
        if index is None:                      # tasks not started yet, as one record
            for i in expand_tasks(job.get('array_task_string')):
                tasks.setdefault(i, {'index': i, 'state': 'PENDING', 'exit_code': None,
                                     'job_id': None, 'nodes': None,
                                     'start_time': None, 'end_time': None})
            continue
        tasks[index] = {'index': index, 'state': d.state, 'exit_code': d.exit_code,
                        'job_id': d.job_id, 'nodes': d.nodes,
                        'start_time': d.start_time, 'end_time': d.end_time}
        if accounting and d.usage:
            tasks[index]['cpu_seconds'] = d.usage.cpu_seconds
            tasks[index]['peak_memory_mb'] = d.usage.peak_memory_mb
    return [tasks[i] for i in sorted(tasks)]


def combine_array(jobs: List[Dict[str, Any]], accounting: bool = False) -> JobDetails:
    """A job array's records → one JobDetails for the array, with `array_tasks`."""
    first = jobs[0]
    array_id = array_job_id(first)
    out = parse_accounting(first) if accounting else parse_job(first)
    tasks = parse_tasks(jobs, accounting)
    out.job_id = array_id
    out.array_tasks = tasks
    out.state = array_state([t['state'] for t in tasks])
    starts = [t['start_time'] for t in tasks if t['start_time']]
    ends = [t['end_time'] for t in tasks if t['end_time']]
    out.start_time = min(starts) if starts else None
    done = out.state in FINAL_STATES
    out.end_time = max(ends) if ends and done else None
    codes = [t['exit_code'] for t in tasks if t['exit_code'] is not None]
    out.exit_code = next((c for c in codes if c), 0 if codes and done else None)
    out.nodes = ",".join(sorted({t['nodes'] for t in tasks if t['nodes']})) or None
    raw_out = first.get('stdout' if accounting else 'standard_output')
    raw_err = first.get('stderr' if accounting else 'standard_error')
    out.stdout = expand_log_path(raw_out, array_job=array_id, name=out.name, user=out.user) \
        or out.stdout
    out.stderr = expand_log_path(raw_err, array_job=array_id, name=out.name, user=out.user) \
        or out.stderr
    if accounting:
        cpu = [t.get('cpu_seconds') for t in tasks if t.get('cpu_seconds') is not None]
        peak = [t.get('peak_memory_mb') for t in tasks if t.get('peak_memory_mb') is not None]
        out.usage = Usage(cpu_seconds=sum(cpu) if cpu else None,
                          peak_memory_mb=max(peak) if peak else None,
                          elapsed_seconds=(out.end_time - out.start_time)
                          if out.end_time and out.start_time else None)
    return out


def parse_jobs(jobs: List[Dict[str, Any]], accounting: bool = False) -> Optional[JobDetails]:
    """GET job/{id} records → JobDetails; a job array becomes one entry with its tasks."""
    if not jobs:
        return None
    if array_job_id(jobs[0]):
        return combine_array(jobs, accounting)
    return parse_accounting(jobs[0]) if accounting else parse_job(jobs[0])


def parse_job(job: Dict[str, Any]) -> JobDetails:
    """GET /slurm/vX/job/{id} → JobDetails (API v0.0.38 to v0.0.44)."""
    rc, sig = _exit(job.get('exit_code'))
    job_id = job.get('job_id')
    name, user = job.get('name'), job.get('user_name')
    return JobDetails(
        job_id=job_id, name=name,
        state=_first(job.get('job_state')),
        reason=(job.get('state_reason') if job.get('state_reason') not in ('None', '') else None),
        partition=job.get('partition') or None,
        nodes=job.get('nodes') or None,
        submit_time=_time(job.get('submit_time')),
        start_time=_time(job.get('start_time')),
        end_time=_time(job.get('end_time')),
        exit_code=rc, signal=sig,
        cpus=_int(job.get('cpus')),
        memory_mb=_int(job.get('memory_per_node')),
        time_limit_minutes=_int(job.get('time_limit')),
        stdout=expand_log_path(job.get('standard_output'), job_id, name, user),
        stderr=expand_log_path(job.get('standard_error'), job_id, name, user),
        working_directory=job.get('current_working_directory'),
        user=user, account=job.get('account') or None,
        source='scheduler')


def _tres(items: List[Dict[str, Any]], kind: str) -> Optional[float]:
    for t in items or []:
        if t.get('type') == kind and (t.get('count') or 0) >= 0:
            return float(t['count'])
    return None


def parse_accounting(job: Dict[str, Any]) -> JobDetails:
    """GET /slurmdb/vX/job/{id} → JobDetails with Usage."""
    t = job.get('time') or {}
    steps = job.get('steps') or []
    cpu = sum(_seconds((s.get('time') or {}).get('total')) for s in steps) or \
        _seconds(t.get('total')) or None
    peaks = [_tres(((s.get('tres') or {}).get('requested') or {}).get('max'), 'mem')
             for s in steps]
    peaks = [p for p in peaks if p]
    rc, sig = _exit(job.get('exit_code'))
    state = job.get('state') or {}
    req = job.get('required') or {}
    return JobDetails(
        job_id=job.get('job_id'), name=job.get('name'),
        state=_first(state.get('current')) if isinstance(state, dict) else _first(state),
        reason=(state.get('reason') if isinstance(state, dict)
                and state.get('reason') not in ('None', '') else None),
        partition=job.get('partition') or None,
        nodes=job.get('nodes') or None,
        submit_time=_time(t.get('submission')),
        start_time=_time(t.get('start')),
        end_time=_time(t.get('end')),
        exit_code=rc, signal=sig,
        cpus=_int(req.get('CPUs')),
        memory_mb=_int(req.get('memory_per_node')),
        time_limit_minutes=_int(t.get('limit')),
        stdout=job.get('stdout_expanded') or job.get('stdout') or None,
        stderr=job.get('stderr_expanded') or job.get('stderr') or None,
        working_directory=job.get('working_directory'),
        user=job.get('user'), account=job.get('account') or None,
        usage=Usage(cpu_seconds=cpu,
                    peak_memory_mb=(max(peaks) / 2**20) if peaks else None,
                    elapsed_seconds=number(t.get('elapsed'))),
        source='accounting')


def parse_node(node: Dict[str, Any]) -> NodeUsage:
    """One entry of GET /slurm/vX/nodes (cpu_load is reported x100)."""
    load = number(node.get('cpu_load'))
    state = node.get('state')
    return NodeUsage(
        name=node.get('name') or node.get('hostname'),
        state=_first(state) if isinstance(state, list) else state,
        partitions=list(node.get('partitions') or []),
        cpus=_int(node.get('cpus')), alloc_cpus=_int(node.get('alloc_cpus')),
        cpu_load=None if load is None else load / 100,
        memory_mb=_int(node.get('real_memory')),
        alloc_memory_mb=_int(node.get('alloc_memory')),
        free_memory_mb=_int(node.get('free_mem')))


# a refresh asks for every job at once from this many unfinished jobs up
BATCH_MIN = 4


class SlurmExecutor(Executor):

    def __init__(self, profile: str):
        self.rest = SlurmREST(profile)
        self.api_version = str(self.rest.profile.api_version)

    def _get(self, url: str) -> List[Dict[str, Any]]:
        response = requests.get(url, headers=self.rest.headers(),
                                **self.rest.endpoint.request_kwargs())
        try:
            data = read_json(response, self.api_version)
        except RuntimeError:
            return []
        return data.get('jobs') or []

    def state(self, job_id) -> Optional[str]:
        """From slurmctld, or from accounting once slurmctld has forgotten the job."""
        try:
            state = self.rest.job_state(job_id)
        except RuntimeError:
            state = None
        if state is None:
            acct = self.accounting(job_id)
            state = acct.state if acct else None
        return state

    def states(self, job_ids: List[Any]) -> Dict[str, Optional[str]]:
        """Several jobs' states in one request to slurmctld, not one per job.

        Watching a run used to ask for each unfinished job on every poll: about two
        controller requests per job per poll, so a 1,000-job run polled every 10 s asked
        slurmctld some 200 times a second (test plan E2). Now one GET /jobs answers for
        all of them. Jobs slurmctld has already forgotten (MinJobAge) are looked up one
        at a time, from accounting, as before. A run with only a few jobs left keeps
        asking for each, since a list of every job on a busy cluster costs more than a
        handful of single lookups."""
        ids = [str(j) for j in job_ids]
        if len(ids) < BATCH_MIN:
            return super().states(ids)
        from ..lib.slurmrest import parse_job_state
        try:
            jobs = self._get(f"{self.rest.base}/jobs")
        except requests.RequestException:
            return super().states(ids)
        wanted = set(ids)
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for job in jobs:
            parent = job.get('array_job_id')
            if isinstance(parent, dict):
                parent = parent.get('number') if parent.get('set', True) else None
            key = str(parent) if parent else str(job.get('job_id'))
            if key in wanted:
                grouped.setdefault(key, []).append(job)
        out: Dict[str, Optional[str]] = {}
        for jid in ids:
            if jid in grouped:
                out[jid] = parse_job_state({'jobs': grouped[jid]})
            else:
                out[jid] = self.state(jid)           # forgotten by slurmctld: accounting
        return out

    def details(self, job_id) -> Optional[JobDetails]:
        return parse_jobs(self._get(f"{self.rest.base}/job/{job_id}"))

    def accounting(self, job_id) -> Optional[JobDetails]:
        """None when the cluster has no slurmdbd (or slurmrestd doesn't expose it)."""
        root = self.rest.endpoint.root()
        try:
            jobs = self._get(f"{root}/slurmdb/v{self.api_version}/job/{job_id}")
        except requests.RequestException:
            return None
        return parse_jobs(jobs, accounting=True)

    def cancel(self, job_id) -> None:
        self.rest.cancel(job_id)

    def find_tagged(self, prefix: str) -> Dict[str, Any]:
        """Every job slurmctld still holds (GET /jobs), by its catena tag. Finished jobs
        drop out of slurmctld after MinJobAge (5 minutes by default)."""
        from ..lib.slurmrest import tagged_jobs
        return tagged_jobs(self._get(f"{self.rest.base}/jobs"), prefix)

    def nodes(self, partition: Optional[str] = None) -> List[NodeUsage]:
        response = requests.get(f"{self.rest.base}/nodes", headers=self.rest.headers(),
                                **self.rest.endpoint.request_kwargs())
        data = read_json(response, self.api_version)
        out = [parse_node(n) for n in data.get('nodes') or []]
        if partition:
            out = [n for n in out if partition in n.partitions]
        return sorted(out, key=lambda n: n.name or '')
