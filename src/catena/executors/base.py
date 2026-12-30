# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# states after which a job never runs again. 'SKIPPED' and 'REUSED' are catena's
# own: a job cancelled because an afterok parent failed, and a job not run because
# its outputs were taken from an earlier run
FINAL_STATES = frozenset({'COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT',
                          'OUT_OF_MEMORY', 'NODE_FAIL', 'PREEMPTED', 'BOOT_FAIL',
                          'DEADLINE', 'SKIPPED', 'REUSED'})
# states whose outputs children can use
SUCCESS_STATES = frozenset({'COMPLETED', 'REUSED'})
# the state an array shows when its tasks ended differently: the first of these present
ARRAY_FAILURES = ('FAILED', 'OUT_OF_MEMORY', 'TIMEOUT', 'NODE_FAIL', 'BOOT_FAIL',
                  'DEADLINE', 'PREEMPTED', 'CANCELLED')


def array_state(states: List[Optional[str]]) -> Optional[str]:
    """
    One state for a job array from its tasks' states: RUNNING while any task runs
    or some have finished and others wait, PENDING before any starts, COMPLETED when
    every task completed, else the worst way a task ended (FAILED first).
    """
    states = [s for s in states if s]
    if not states:
        return None
    unfinished = [s for s in states if s not in FINAL_STATES]
    if unfinished:
        if any(s != 'PENDING' for s in unfinished) or len(unfinished) < len(states):
            return 'RUNNING'
        return 'PENDING'
    if all(s in SUCCESS_STATES for s in states):
        return 'COMPLETED'
    for s in ARRAY_FAILURES:
        if s in states:
            return s
    return next(s for s in states if s not in SUCCESS_STATES)


@dataclass
class Usage:
    """Resources a finished job used, from the scheduler's accounting."""
    cpu_seconds: Optional[float] = None       # user + system, all steps
    peak_memory_mb: Optional[float] = None    # largest step's peak RSS
    elapsed_seconds: Optional[float] = None


@dataclass
class JobDetails:
    """What the scheduler knows about one job, in one shape for every executor."""
    job_id: Any
    name: Optional[str] = None
    state: Optional[str] = None
    reason: Optional[str] = None
    partition: Optional[str] = None
    nodes: Optional[str] = None
    submit_time: Optional[float] = None       # epoch seconds
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    exit_code: Optional[int] = None
    signal: Optional[str] = None
    cpus: Optional[int] = None
    memory_mb: Optional[int] = None           # requested, per node
    time_limit_minutes: Optional[int] = None
    stdout: Optional[str] = None              # expanded paths on the cluster
    stderr: Optional[str] = None
    working_directory: Optional[str] = None
    user: Optional[str] = None
    account: Optional[str] = None
    usage: Optional[Usage] = None
    source: str = 'scheduler'                 # 'scheduler' or 'accounting'
    # a job array: one entry per task, {index, state, exit_code, job_id, nodes,
    # start_time, end_time}; the fields above summarise the whole array
    array_tasks: Optional[List[Dict[str, Any]]] = None

    def array_counts(self) -> Optional[Dict[str, int]]:
        """{state: number of tasks} for a job array, else None."""
        if not self.array_tasks:
            return None
        out: Dict[str, int] = {}
        for t in self.array_tasks:
            out[t.get('state') or 'UNKNOWN'] = out.get(t.get('state') or 'UNKNOWN', 0) + 1
        return out

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'JobDetails':
        data = dict(data)
        usage = data.pop('usage', None)
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known, usage=Usage(**usage) if usage else None)


@dataclass
class NodeUsage:
    """One compute node's load right now, from the scheduler."""
    name: str
    state: Optional[str] = None
    partitions: List[str] = field(default_factory=list)
    cpus: Optional[int] = None
    alloc_cpus: Optional[int] = None
    cpu_load: Optional[float] = None          # load average (1.0 = one busy core)
    memory_mb: Optional[int] = None           # configured
    alloc_memory_mb: Optional[int] = None     # allocated to jobs
    free_memory_mb: Optional[int] = None      # free as the OS sees it

    @property
    def cpu_percent(self) -> Optional[float]:
        if self.cpu_load is None or not self.cpus:
            return None
        return min(100.0, self.cpu_load / self.cpus * 100)

    @property
    def memory_used_mb(self) -> Optional[int]:
        if self.memory_mb is None or self.free_memory_mb is None:
            return None
        return max(0, min(self.memory_mb, self.memory_mb - self.free_memory_mb))

    def to_dict(self) -> Dict[str, Any]:
        return {**asdict(self), 'cpu_percent': self.cpu_percent,
                'memory_used_mb': self.memory_used_mb}


class Executor(ABC):
    """Submits and observes jobs on one cluster."""

    @abstractmethod
    def state(self, job_id) -> Optional[str]: ...

    @abstractmethod
    def details(self, job_id) -> Optional[JobDetails]:
        """Everything the scheduler still knows about the job (None if forgotten)."""

    @abstractmethod
    def accounting(self, job_id) -> Optional[JobDetails]:
        """The job from the accounting database, if the cluster has one."""

    @abstractmethod
    def cancel(self, job_id) -> None: ...

    def states(self, job_ids: List[Any]) -> Dict[str, Optional[str]]:
        """The state of several jobs, by job id (as strings). Executors that can ask for
        many jobs at once do so; this default asks one at a time."""
        return {str(j): self.state(j) for j in job_ids}

    def find_tagged(self, prefix: str) -> Dict[str, Any]:
        """Jobs the scheduler has whose catena tag starts with `prefix`, as {job name:
        job id}. Executors that can't search say nothing was found."""
        return {}

    def nodes(self, partition: Optional[str] = None) -> List[NodeUsage]:
        """Compute nodes and their current load (empty if the executor can't tell)."""
        return []


def expand_log_path(path: Optional[str], job_id=None, name: Optional[str] = None,
                    user: Optional[str] = None, array_job=None,
                    task=None) -> Optional[str]:
    """Fill in the Slurm filename patterns catena uses: %j %x %u %A %a %%.
    A pattern with no value (%a without a task) is left as it is."""
    if not path:
        return path
    out, i = [], 0
    while i < len(path):
        c = path[i]
        if c == '%' and i + 1 < len(path):
            nxt = path[i + 1]
            rep = {'j': job_id, 'x': name, 'u': user, '%': '%',
                   'A': array_job if array_job is not None else job_id, 'a': task}.get(nxt)
            if rep is not None:
                out.append(str(rep))
                i += 2
                continue
        out.append(c)
        i += 1
    return ''.join(out)
