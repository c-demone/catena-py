# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Executors: the scheduler behind catena. Everything above this layer (the run
store, the CLI, later the HTTP API) talks to an Executor, so a Kubernetes
executor can sit next to Slurm without changing them.
"""
from .base import (Executor, JobDetails, NodeUsage, Usage, FINAL_STATES, SUCCESS_STATES,
                   array_state, expand_log_path)
from .slurm import SlurmExecutor


def executor_for(profile: str) -> Executor:
    """The executor for a cluster profile ('name' or 'name@conf.yml')."""
    from ..lib.slurmrest import load_profile
    backend = getattr(load_profile(profile), 'backend', None) or 'slurm'
    if backend == 'local':
        from .local import LocalExecutor
        return LocalExecutor()
    if backend != 'slurm':
        raise NotImplementedError(f"backend '{backend}' is not supported yet")
    return SlurmExecutor(profile)


__all__ = ['Executor', 'JobDetails', 'NodeUsage', 'Usage', 'FINAL_STATES', 'SUCCESS_STATES',
           'array_state',
           'SlurmExecutor',
           'executor_for', 'expand_log_path']
