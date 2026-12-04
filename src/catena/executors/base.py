# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# states after which a job never runs again ('SKIPPED' is catena's own: a job
# cancelled because an afterok parent failed)
FINAL_STATES = frozenset({'COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT',
                          'OUT_OF_MEMORY', 'NODE_FAIL', 'PREEMPTED', 'BOOT_FAIL',
                          'DEADLINE', 'SKIPPED'})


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

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'JobDetails':
        data = dict(data)
        usage = data.pop('usage', None)
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known, usage=Usage(**usage) if usage else None)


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


def expand_log_path(path: Optional[str], job_id=None, name: Optional[str] = None,
                    user: Optional[str] = None) -> Optional[str]:
    """Fill in the Slurm filename patterns catena uses: %j %x %u %%."""
    if not path:
        return path
    out, i = [], 0
    while i < len(path):
        c = path[i]
        if c == '%' and i + 1 < len(path):
            nxt = path[i + 1]
            rep = {'j': job_id, 'x': name, 'u': user, '%': '%'}.get(nxt)
            if rep is not None:
                out.append(str(rep))
                i += 2
                continue
        out.append(c)
        i += 1
    return ''.join(out)
