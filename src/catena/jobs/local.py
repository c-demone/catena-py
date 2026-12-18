# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
A job for the local executor (`--cluster local`, or a profile with `backend: local`).
It has the parts of a SlurmJob that a manifest run uses: the same script rendering
and job driver, dependencies by job id, submit, state and cancel.
"""
import os
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from loguru import logger

from ..executors.base import FINAL_STATES
from ..executors.local import LocalExecutor
from ..lib import env, lux
from ..lib.scripts import JobScript
from .slurm import CLUSTER_PREFIX, cluster_script

# never handed to a local job: tokens for the clusters
SECRET_PREFIXES = ('CATENA_TOKEN_', 'SLURM_JWT')


def merge_env(base: Dict[str, str], extra: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """env_extra over `base`: ':x' appends to the current value, 'x:' prepends, else replaces."""
    out = dict(base)
    for key, value in (extra or {}).items():
        value = str(value)
        if value.startswith(':'):
            out[key] = f"{out[key]}{value}" if out.get(key) else value[1:]
        elif value.endswith(':'):
            out[key] = f"{value}{out[key]}" if out.get(key) else value[:-1]
        else:
            out[key] = value
    return out


class LocalJob:

    FINAL_STATES = FINAL_STATES

    def __init__(self, name: str, profile: str = 'local', env_modules: Optional[list] = None,
                 env_extra: Optional[Dict[str, Any]] = None, job_script: Optional[str] = None,
                 job_script_args: Optional[List[str]] = None, command: Optional[str] = None,
                 dependencies=None, inputs=None, outputs=None, retries=None, retry_delay=None,
                 timeout=None, array=None, array_parallel=None, container=None,
                 standard_out: Optional[str] = None, standard_error: Optional[str] = None,
                 remote: bool = False, **ignored):
        from ..models.job_manifest import ArraySpec, ContainerSpec, array_spec
        self.name = name
        self.profile = profile
        self.job_script = job_script
        self.job_script_args = job_script_args
        self.dependencies, self.inputs, self.outputs = dependencies, inputs, outputs
        self.env_modules, self.env_extra = env_modules, env_extra
        self.depmap = defaultdict(list)
        self.jobid = None
        self.executor = LocalExecutor()
        # on this computer data is always Lux Local's folders
        self.ignored = sorted(k for k in ignored if k not in ('current_directory', 'lux_backend', 'code_snapshot'))
        self.working_directory = str(ignored.get('current_directory') or env.CONTEXT_ROOT
                                     or os.getcwd())

        if isinstance(job_script, str) and job_script.startswith(CLUSTER_PREFIX):
            raise ValueError(f"'{name}' runs a script on the cluster ({job_script}); "
                             f"the local executor can only run scripts on this machine")
        if isinstance(job_script, str):
            path = job_script if Path(job_script).is_absolute() or env.CONTEXT_ROOT is None \
                else str(Path(env.CONTEXT_ROOT) / job_script)
            with JobScript(path, job_script_args=job_script_args, command=command) as code:
                script, self.code = code.script, code
        elif command:
            script = f"#!/bin/bash\n{command}\n"
            self.code = SimpleNamespace(lang='Shell', script=script)
        else:
            raise ValueError(f"job '{name}' needs a job_script or a command")

        self.array = array if isinstance(array, ArraySpec) else array_spec(array, array_parallel)
        self.container = (ContainerSpec(image=container) if isinstance(container, str)
                          else ContainerSpec(**container) if isinstance(container, dict)
                          else container)
        self.script = lux.wrap_script(script, name, outputs, modules=env_modules,
                                      modules_optional=True,
                                      events='LUX_RUN' in (env_extra or {}),
                                      retries=retries or 0, retry_delay=retry_delay,
                                      timeout=timeout, array=self.array,
                                      container=self.container)
        base = {k: v for k, v in os.environ.items()
                if not k.startswith(SECRET_PREFIXES) and 'BASH_FUNC' not in k}
        self.environment = merge_env(base, env_extra)
        self.request = SimpleNamespace(job=SimpleNamespace(standard_out=standard_out,
                                                           standard_error=standard_error))

    @property
    def user(self) -> str:
        import getpass
        return getpass.getuser()

    def submit(self, job_monitor: bool = False, delay: int = 0):
        deps: Dict[str, List[str]] = {}
        for kind, parents in self.depmap.items():
            if kind == 'singleton' or not parents:
                continue
            missing = [p.name for p in parents if p.jobid is None]
            if missing:
                raise RuntimeError(f"{self.name}: parents not submitted yet: {missing}")
            deps[kind] = [str(p.jobid) for p in parents]
        self.jobid = self.executor.submit({
            'name': self.name, 'driver': self.script, 'env': self.environment,
            'cwd': self.working_directory,
            'stdout': self.request.job.standard_out, 'stderr': self.request.job.standard_error,
            'dependencies': deps,
            'array': self.array.indices if self.array is not None else None,
            'parallel': (int(self.array.slurm.split('%')[1])
                         if self.array is not None and '%' in self.array.slurm else None),
        })
        logger.info(f"started {self.name} on this machine as {self.jobid}"
                    + (f" (after {deps})" if deps else ""))
        if self.ignored:
            logger.debug(f"{self.name}: Slurm options not used locally: {', '.join(self.ignored)}")

    def state(self) -> Optional[str]:
        return self.executor.state(self.jobid) if self.jobid else None

    def cancel(self):
        if self.jobid is not None:
            self.executor.cancel(self.jobid)

    def __repr__(self):
        return f"{self.name} {self.jobid}"
