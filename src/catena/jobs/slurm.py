# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from types import SimpleNamespace
import os
import sys
from typing import Optional, Dict, List, Callable, Any, Union
import requests
import importlib.resources as pkg_resources
from pathlib import Path
from subprocess import PIPE
import time
from loguru import logger
import subprocess
import json
from collections import defaultdict

import catena.lib as lib
from catena.models.job_manifest import DependencyType
from ..models import (SlurmSubmit, SlurmCluster, 
                      SlurmModel, CatenaConfig)
from catena.lib import env, _read_code, ContextTree
from catena.lib import lux
from catena.lib.lux_backends import backend_for
from catena.lib.slurmrest import parse_job_state, read_json
from catena.lib.slurm_payload import submit_body
from catena.lib.credentials import provider_for, local_user
from catena.lib.connection import endpoint_for
from catena.lib.scripts import JobScript

# log sinks are configured by the application (see catena.lib.log.setup);
# importing the library no longer creates ./logs in the working directory


CLUSTER_PREFIX = 'cluster:'

# Submitting: how often to try when slurmrestd can't be reached or answers 502-504,
# and the first wait between tries (doubled each time, at most 30 s).
# CATENA_SUBMIT_ATTEMPTS overrides the count.
SUBMIT_ATTEMPTS = 5
SUBMIT_BACKOFF = 1.0
RETRY_STATUS = {502, 503, 504}

# how to run a script that lives on the cluster, by extension
CLUSTER_RUNNERS = {
    '.py': ('Python', ['python3']),
    '.r': ('R', ['Rscript']),
    '.jl': ('Julia', ['julia']),
    '.sh': ('Shell', ['bash']),
    '.bash': ('Shell', ['bash']),
    '.js': ('JavaScript', ['node']),
    '.pl': ('Perl', ['perl']),
}


def cluster_script(path: str, args: Optional[List[str]] = None,
                   command: Optional[str] = None):
    """
    A bash script that runs `path` in place on the cluster. Relative paths
    resolve against the job's working directory; '~/' is the user's home there.
    Returns (script, language).
    """
    import shlex
    from pathlib import PurePosixPath
    if not path:
        raise ValueError("cluster: needs a path, e.g. cluster:/home/me/train.py")
    quoted = ('"$HOME"/' + shlex.quote(path[2:])) if path.startswith('~/') else shlex.quote(path)
    suffix = PurePosixPath(path).suffix.lower()
    if command:
        lang, runner = 'custom', shlex.split(command)
    elif suffix == '.m':
        name = PurePosixPath(path).stem
        folder = str(PurePosixPath(path).parent)
        lang, runner = 'MATLAB', None
        line = f"cd {shlex.quote(folder)} && exec matlab -batch {shlex.quote(name)}"
    else:
        lang, runner = CLUSTER_RUNNERS.get(suffix, ('executable', []))
    if runner is not None:
        line = ' '.join(['exec'] + [shlex.quote(r) for r in runner] + [quoted]
                        + [shlex.quote(str(a)) for a in (args or [])])
    return f"#!/bin/bash\n# runs {path} on the cluster\n{line}\n", lang


class SlurmJob:
    
    """
    The `SlurmJob` object is the most basic type of job in the `catena` library.

    The `SlurmJob` class provides a dynamic object for storing all information 
    required to launch a job through the SLURM REST API programmatically, in
    Python. This type of SLURM `Job` is *best suited* for orchestrating work
    through the SLURM scheduler ***locally***, meaning this class is best used
    in a script run on an HPC cluster with SLURM as the scheduler.

    *This class is meant to be extended by other job types*

    Attributes:
        job_options: [SlurmSubmit](../models/slurm_job_models.md#slurm_submit) model 
            containing all SLURM sbatch options

        name: SLURM job name, used to define the attribute of the same name in 
            `job_options`
        
        user: user-id of the user initializing this class. This will default to the
            user that has called this class (i.e you). 
        
        env_modules: list module names that should be loaded when submitting the job
            to a SLURM scheduler and made available to the environment running the job. 
            For example,  `['anaconda3/2021.11', 'matlab/96']`
        
        env_extra: dictionary of extra environment variables to export to the
            environment running the job submitted to a SLURM scheduler. For
            example, `{'MYVAR': '/path/to/stuff'}`. See how to 
            [append, prepend, or replace](../examples/example1.md#env_extra_feats)

        job_script: path to the script, either relative or absolute. The `~` is
            also excepted and converted to the appropriate absolute path for the 
            current users directory. ***If*** using relative paths, be sure to
            understand where the paths should be relative to, to appropriately
            locate your scripts.
        
        job_script_args: list of arguments to pass to the job_script when
            it is executed. For example, `job_script_args=['--version']`
        
        command: custom command to use when running `job_script`. If defined, the
            the script provided will be run as an executable with this command
            prepended. For example, command='python -m' would result in the
            `job_script` being called as: `python -m <job_script>`. Generally,
            the default should give the right result.
        
        user: Slurm user name to send with the token. Default: the cluster
            profile's `user`, else the user inside the token, else the local user.

        jwt_lifespan: lifespan in seconds of tokens from `scontrol token`
            (profiles with `auth: scontrol`; the profile's `token_lifespan`
            wins when set). Credentials come from catena.lib.credentials.
        
        pyflake: if the defined `job_script` is a .py script, it will be flaked 
            for un-used imports before stored internally.

    """

    job_options: SlurmSubmit = SlurmSubmit

    # env vars forwarded from the submitting shell (module system needs these)
    PASS_ENV = ('PATH', 'LD_LIBRARY_PATH', 'LIBRARY_PATH', 'CPATH', 'MANPATH',
                'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'TZ',
                'MODULEPATH', 'LOADEDMODULES', '_LMFILES_', 'LMOD_CMD',
                'PYTHONPATH', 'R_LIBS_USER', 'JULIA_DEPOT_PATH')

    _state = {}

    def __init__(self,
                 name:str, 
                 profile: str,
                 user: Optional[str] = None,
                 env_modules: Optional[list] = None,
                 env_extra: Optional[Dict[str, Any]] = None,
                 job_script: Optional[Union[Callable[..., Any], str]] = None,
                 job_script_args: Optional[List[str]] = None,
                 dependencies: Optional[Dict[DependencyType, Union[str, List[str]]]] = None,
                 inputs: Optional[Dict[str, str]] = None,
                 outputs: Optional[Dict[str, Any]] = None,
                 command: Optional[str] = None, 
                 jwt_lifespan: Optional[int] = 7200,
                 remote: bool = False,
                 pyflake: Optional[bool] = True,
                 retries: Optional[int] = None,
                 retry_delay: Optional[int] = None,
                 timeout: Optional[int] = None,
                 array: Any = None,
                 array_parallel: Optional[int] = None,
                 container: Any = None,
                 lux_backend: Optional[str] = None,
                 code_snapshot: Optional[str] = None,
                 **kwargs
                ):
        
        
        self.name: str = name
        self.profile: Union[str, SlurmCluster] = profile
        self.profile_name: str = profile.split('@')[0] if isinstance(profile, str) else getattr(profile, 'name', 'default')
        self.pyflake: Optional[bool] = pyflake
        self.job_script: Optional[Union[Callable[..., Any], str]] = job_script
        self.command: Optional[str]  = command
        self.dependencies = dependencies
        self.inputs = inputs
        self.outputs = outputs
        self.depmap = defaultdict(list)   # filled by TaskDAG

        # if context not set, set context root to callable path
        if not env.CONTEXT_ROOT:
            cpath = Path(sys.argv[0])
            if (cpath.is_file() and
                'site-packages' not in sys.argv[0].split(os.path.sep)):
                env.CONTEXT_ROOT = Path(cpath.resolve()).parent
                if (isinstance(self.job_script, str)
                        and not self.job_script.startswith(CLUSTER_PREFIX)):
                    self.job_script = str(Path(env.CONTEXT_ROOT) / self.job_script)

        # where the job starts on the cluster: the manifest's folder by default
        self.working_directory: str = str(env.CONTEXT_ROOT or os.getcwd())

        # 'cluster:/path' = a script that already lives on the cluster: run it
        # in place. Anything else is read here and sent inline with the job.
        if isinstance(self.job_script, str) and self.job_script.startswith(CLUSTER_PREFIX):
            self.job_script_args = job_script_args
            self.script, lang = cluster_script(self.job_script[len(CLUSTER_PREFIX):],
                                               job_script_args, command)
            self.code = SimpleNamespace(lang=lang, script=self.script)

        elif isinstance(self.job_script, str):
            self.job_script_args: Optional[List[str]] = job_script_args
            with JobScript(self.job_script, 
                    job_script_args=self.job_script_args, command=command) as code:
                self.script = code.script
                self.code = code

        elif command:
            # a job with only a command: run it in bash
            self.job_script_args = job_script_args
            self.script = f"#!/bin/bash\n{command}\n"
            self.code = SimpleNamespace(lang='Shell', script=self.script)
        else:
            raise ValueError(f"job '{self.name}' needs a job_script or a command")


        #self.__context_tree = ContextTree
        # TODO: allow being passed a function
        # else: 
        #    with PyFunction(job_script) as code:
        #        self.script = code.script

        
        # credentials come from the profile's provider (scontrol or token),
        # shared by every job of the profile; an explicit user wins
        if jwt_lifespan and getattr(self.profile, 'token_lifespan', None) in (None, 7200):
            self.profile.__dict__['token_lifespan'] = jwt_lifespan
        self.credentials = provider_for(self.profile_name, self.profile)
        self._user = user

        # build request url
        self.api_version = self.profile.api_version
        self.host = self.profile.api_host
        self.endpoint = endpoint_for(self.profile_name, self.profile)
        
        # environment modules are loaded by the job driver on the compute node,
        # where the module system lives (not here, which may be a laptop)
        self.env_modules: Optional[list] = env_modules
        self.env_extra: Optional[Dict[str, Any]] = env_extra
        self.remote = remote
        if remote:
            # catena doesn't share the cluster's filesystem or environment: send
            # a plain PATH and the job's own variables; the driver runs a login
            # shell for the user's cluster environment and re-applies env_extra
            # (':x' appends to the cluster's value)
            self.environment = {'PATH': '/usr/local/bin:/usr/bin:/bin'}
            self.environment.update({k: str(v) for k, v in (env_extra or {}).items()
                                     if not str(v).startswith(':') and not str(v).endswith(':')})
        else:
            self.__set_environment(**kwargs)

        # the bash driver: login shell (remote), modules, env, Lux sealing
        self.retries, self.retry_delay, self.timeout = retries, retry_delay, timeout
        from ..models.job_manifest import ArraySpec, ContainerSpec, array_spec
        self.array = array if isinstance(array, ArraySpec) else array_spec(array, array_parallel)
        self.container = (ContainerSpec(image=container) if isinstance(container, str)
                          else ContainerSpec(**container) if isinstance(container, dict)
                          else container)
        self.script = lux.wrap_script(self.script, self.name, self.outputs,
                                      modules=env_modules, login=remote,
                                      exports=env_extra if remote else None,
                                      # jobs of a manifest run report events to the monitor
                                      events='LUX_RUN' in (env_extra or {}),
                                      retries=retries or 0, retry_delay=retry_delay,
                                      timeout=timeout, array=self.array,
                                      container=self.container,
                                      seal_shell=backend_for(lux_backend).seal_shell(),
                                      code=code_snapshot)

        # build request
        self.request = SlurmModel(job=self.job_options(environment=self.environment, 
                                            name=self.name, **kwargs),
                                script=self.script)
        if self.array is not None:
            self.request.job.array = self.array.slurm
        self.jobid = None
        self.monitor_polls = 0
        self.job_monitor = {}

    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        pass
    
    def __str__(self):
        
        job_sum = self.request.job.model_dump()
        job_sum = {k:v for k,v in job_sum.items() if 'environment' not in k}
        job_sum = {k:v for k,v in job_sum.items() if 'name' not in k}
        job_string = ''
        for key, val in job_sum.items():
            job_string += f'\t\t{key}: {val}\n'

        formatted_script = '\n'.join(['\t\t{}'.format(x) for x in self.script.split("\n")])
        # should add if statement to add additional attributes that appear after submitting or begining to monitor
        import textwrap
        return textwrap.dedent(f"""
        🤖 User: {self.user}
        📇 Job Name: {self.name}
        📜 Job Script Language: {self.code.lang}
        🎟️  Auth: {self.credentials.describe()}
        🌐 Cluster: {self.endpoint.describe()}
        🐍 Pyflake: {self.pyflake}
        🕹️  Modules: {self.env_modules}
        🎛️  Extra Env: {self.env_extra}

        📡 Request Summary:
          🛠️ job:
    {job_string}
          📜 script:
    {formatted_script}
        """)

    def __repr__(self):
        return f"{self.name} {self.jobid}"

    def context_tree(self):
        ctx_tree = ContextTree.render()

    def __set_environment(self, **kwargs):

        # parse current environment 
        # only forward what a job needs to run - never the whole shell
        # (tokens/secrets in os.environ would end up in the Slurm request)
        local_env = {k: os.environ[k] for k in self.PASS_ENV if k in os.environ}

        # add user defined env vars to local environmnet
        if self.env_extra is not None:

            # create local copy of extra_env
            udef = self.env_extra.copy()
            
            for key in self.env_extra.keys():
                
                # set to user defined value when not defined in local env
                if local_env.get(key) is None:
                    local_env[key] = str(udef.pop(key))
                
                # prepend user defined value to local env when defined locally
                else:
                    uval = str(udef.pop(key))
                    
                    # if var def starts with : then append to local env value
                    if uval.startswith(":"):
                        local_env[key] = f"{local_env[key]}{uval}"
                    
                    # if var def ends with : then prepend to local env value
                    elif uval.endswith(":"):
                        local_env[key] = f"{uval}{local_env[key]}"
                    
                    # else overwrite the local env value
                    else:
                        local_env[key] = uval

        # remove json type variables that don't do well with requests
        local_env = {k: v for k, v in local_env.items() if 'BASH_FUNC' not in k}

        self.environment = local_env

    @property
    def profile(self):
        return self.__profile

    @profile.setter
    def profile(self, prof:str):
        """
        The default catena configuration file is expected in ~/.catena/conf.yml.
        When the profile name alone is provided, catena will automatically look
        at this path to find the profile. To define a profile defined at a non-
        default path, one should specify 
        
            prof = profile_name@/path/to/config/file.yml
        """
        if '@' in prof:
           conf = CatenaConfig.read(prof.split('@')[-1])
           self.__profile = conf.get_profile(prof.split('@')[0])
        else:
            conf = CatenaConfig.read()
            self.__profile = conf.get_profile(prof)
        return self.__profile

    @property
    def user(self) -> str:
        """Slurm user the job runs as: explicit, the profile's, the token's, or local."""
        return self._user or self.credentials.credential().user

    @property
    def depstr(self):
        """
        Slurm --dependency string, e.g. 'afterok:101:102,afterany:103'.
        Only valid once every parent has been submitted.
        """
        parts = []
        for deptype, deps in self.depmap.items():
            if deptype == 'singleton':
                parts.append('singleton')
                continue
            if not deps:
                continue
            missing = [d.name for d in deps if d.jobid is None]
            if missing:
                raise RuntimeError(f"{self.name}: parents not submitted yet: {missing}")
            parts.append(f"{deptype}:" + ":".join(str(d.jobid) for d in deps))
        return ",".join(parts)
                

    def submit(self, job_monitor: Optional[bool]=False, delay: Optional[int]=0):
        """
        Submit a simple local script

        Need to check for shebangs #! in script (needed)
        Need to load the right environment modules to run the script
        remote submit should have options to copy local data to remote cluster in working directory for job
        """
        # resolved here, not in __init__: parent job ids only exist now
        dep = self.depstr
        if dep:
            self.request.job.dependency = dep

        # Every job carries a tag in Slurm's `comment`, so a submission whose answer was
        # lost can be found instead of sent again (test plan E1: a connection that drops
        # after slurmctld accepted the job used to stop the run, and a blind retry would
        # submit the job twice). A comment the manifest set is kept after the tag.
        tag = self.submit_tag
        own = self.request.job.comment
        if not (own or '').startswith(tag):
            self.request.job.comment = f"{tag} {own}" if own else tag

        attempts = max(1, int(os.environ.get('CATENA_SUBMIT_ATTEMPTS', SUBMIT_ATTEMPTS)))
        for attempt in range(1, attempts + 1):
            try:
                response = requests.post(self.url,
                                         data=json.dumps(self.payload()),
                                         headers=self.request_header(),
                                         **self.endpoint.request_kwargs())
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                problem = e
            else:
                if response.status_code not in RETRY_STATUS:
                    break
                problem = RuntimeError(f"HTTP {response.status_code}")
            # The request may still have reached slurmctld: look before sending it again.
            found = self.find_submitted(tag)
            if found is not None:
                self.jobid = found
                self.response = {'job_id': found, 'errors': [], 'found_by_tag': True}
                logger.warning(f"submitted {self.name} as {found}: the answer was lost "
                               f"({problem}), and the job was found by its tag")
                return self._submitted(dep, delay)
            if attempt == attempts:
                from catena.lib.slurmrest import explain
                raise RuntimeError(
                    f"submit of '{self.name}' failed after {attempts} attempts: "
                    f"{explain(problem) if isinstance(problem, requests.RequestException) else problem}. "
                    "Nothing was submitted for this job; `catena retry` submits what is missing"
                ) from None
            wait = min(SUBMIT_BACKOFF * 2 ** (attempt - 1), 30)
            logger.warning(f"submit of {self.name} failed ({problem}); "
                           f"trying again in {wait:g} s ({attempt}/{attempts})")
            time.sleep(wait)

        self.response = read_json(response, self.api_version)
        errors = [e for e in self.response.get('errors', []) if e]
        if not response.ok or errors or 'job_id' not in self.response:
            raise RuntimeError(f"submit of '{self.name}' failed "
                               f"(HTTP {response.status_code}): {errors or self.response}")
        self.jobid = self.response['job_id']
        return self._submitted(dep, delay)

    def _submitted(self, dep: str, delay: Optional[int]):
        logger.info(f"submitted {self.name} as {self.jobid}"
                    + (f" ({dep})" if dep else ""))
        if delay and delay > 0:
            time.sleep(delay)

    @property
    def submit_tag(self) -> str:
        """`catena:<run id>:<job name>`, unique to this job of this run. Outside a manifest
        run (a job submitted on its own) a random id stands in for the run."""
        from catena.lib.slurmrest import tag_for
        run = (self.env_extra or {}).get('LUX_RUN')
        if not run:
            if getattr(self, '_tag_id', None) is None:
                import uuid
                self._tag_id = uuid.uuid4().hex[:12]
            run = self._tag_id
        return tag_for(run, self.name)

    def find_submitted(self, tag: str) -> Optional[int]:
        """The id of a job slurmctld already has with this tag, or None. Asks for every job
        the controller knows (GET /jobs): only used after a submit's answer went missing.
        If the controller can't be asked either, None: the caller then tries again, which
        is the same risk as before the tag existed, and no worse."""
        try:
            response = requests.get(f"{self.endpoint.base(self.api_version)}/jobs",
                                    headers=self.request_header(),
                                    **self.endpoint.request_kwargs())
            data = read_json(response, self.api_version)
        except (requests.RequestException, RuntimeError):
            return None
        if not response.ok:
            return None
        from catena.lib.slurmrest import tagged_jobs
        prefix, _, name = tag.rpartition(':')
        return tagged_jobs(data.get('jobs') or [], prefix + ':').get(name)

    def payload(self) -> dict:
        """
        Request body for job/submit. For slurmrestd v0.0.39+ the job is
        converted to typed values (memory in MB, time in minutes, flags as
        lists), the script goes inside the job and the environment becomes a
        list of 'KEY=VALUE' strings; see catena.lib.slurm_payload.
        """
        body = self.request.model_dump(exclude_unset=True)
        version = tuple(int(x) for x in str(self.api_version).split('.'))
        if version >= (0, 0, 39):
            job = body['job']
            if not (job.get('current_directory') or job.get('current_working_directory')):
                job['current_working_directory'] = self.working_directory
            return submit_body(job, body.pop('script'))
        return body

    def cancel(self):
        """Cancel this job (used when a parent failed and it can never start)."""
        if self.jobid is None:
            return
        requests.delete(self.job_url, headers=self.request_header(),
                        **self.endpoint.request_kwargs())
        logger.warning(f"cancelled {self.name} ({self.jobid})")

    # states after which a job will never run again ('SKIPPED' is catena's own:
    # a job cancelled because an afterok parent failed)
    FINAL_STATES = frozenset({'COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT',
                              'OUT_OF_MEMORY', 'NODE_FAIL', 'PREEMPTED', 'BOOT_FAIL',
                              'DEADLINE', 'SKIPPED'})

    def state(self) -> Optional[str]:
        """Current Slurm state of this job, e.g. 'PENDING', 'RUNNING', 'COMPLETED'."""
        if self.jobid is None:
            return None
        response = requests.get(self.job_url, headers=self.request_header(),
                                **self.endpoint.request_kwargs())
        data = read_json(response, self.api_version)
        state = parse_job_state(data)
        if not response.ok or state is None:
            raise RuntimeError(f"could not read state of {self.name} ({self.jobid}): "
                               f"{data.get('errors') or response.status_code}")
        self.job_state = state
        self._state[self.name] = {'jobid': self.jobid, 'state': state}
        return state

    def monitor(self, poll_time: int = 10, timeout: Optional[int] = None) -> str:
        """Block until the job reaches a terminal state and return it."""
        started = time.time()
        last = None
        while True:
            state = self.state()
            self.monitor_polls += 1
            if state != last:
                logger.info(f"{self.name} ({self.jobid}): {state}")
                last = state
            if state in self.FINAL_STATES:
                return state
            if timeout is not None and time.time() - started > timeout:
                raise TimeoutError(f"{self.name} still {state} after {timeout}s")
            time.sleep(poll_time)


    @property
    def url(self) -> str:
        """job/submit URL (opens the profile's ssh tunnel on first use)."""
        return f"{self.endpoint.base(self.api_version)}/job/submit"

    @property
    def job_url(self) -> str:
        return f"{self.endpoint.base(self.api_version)}/job/{self.jobid}"

    def request_header(self):
        """Request header with the Slurm user name and JWT (renewed if needed)."""
        headers = self.credentials.headers()
        if self._user:
            headers['X-SLURM-USER-NAME'] = self._user
        return headers
