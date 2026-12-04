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
from .base import Executor, JobDetails, NodeUsage, Usage, expand_log_path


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


class SlurmExecutor(Executor):

    def __init__(self, profile: str):
        self.rest = SlurmREST(profile)
        self.api_version = str(self.rest.profile.api_version)

    def _get(self, url: str) -> Optional[Dict[str, Any]]:
        response = requests.get(url, headers=self.rest.headers(),
                                **self.rest.endpoint.request_kwargs())
        try:
            data = read_json(response, self.api_version)
        except RuntimeError:
            return None
        jobs = data.get('jobs') or []
        return jobs[0] if jobs else None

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

    def details(self, job_id) -> Optional[JobDetails]:
        job = self._get(f"{self.rest.base}/job/{job_id}")
        return parse_job(job) if job else None

    def accounting(self, job_id) -> Optional[JobDetails]:
        """None when the cluster has no slurmdbd (or slurmrestd doesn't expose it)."""
        root = self.rest.endpoint.root()
        try:
            job = self._get(f"{root}/slurmdb/v{self.api_version}/job/{job_id}")
        except requests.RequestException:
            return None
        return parse_accounting(job) if job else None

    def cancel(self, job_id) -> None:
        self.rest.cancel(job_id)

    def nodes(self, partition: Optional[str] = None) -> List[NodeUsage]:
        response = requests.get(f"{self.rest.base}/nodes", headers=self.rest.headers(),
                                **self.rest.endpoint.request_kwargs())
        data = read_json(response, self.api_version)
        out = [parse_node(n) for n in data.get('nodes') or []]
        if partition:
            out = [n for n in out if partition in n.partitions]
        return sorted(out, key=lambda n: n.name or '')
