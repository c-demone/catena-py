# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from pydantic import field_validator, model_validator, BaseModel, ConfigDict, RootModel, Field
from typing import (List, Optional, 
                    Dict, Any, Literal, Union)
from collections import namedtuple
from pathlib import Path

from .slurm_submit import SlurmSubmit
from . import ExtendedBaseModel
from rich import print


"""
Job dependency type.

Attributes:
    type: type of dependency, where dependencies can be 
        * after: after the specified job has started
        * afterany: after the specified job has terminated 
        * afterok: after the specified job has finished with exit code of zero
        * afternotok: after the specfied job has finished with non-zero exit code
        * singleton: after all previously launched jobs of the same name and user have ended.
"""
DependencyType = Literal['after', 'afterany', 'afterok', 'afternotok', 'singleton']


def parse_duration(value: Union[int, str], allow_zero: bool = False) -> int:
    """Seconds from 90, '90', '90s', '30m', '2h', '1h30m' or '1d'."""
    import re
    if isinstance(value, bool):
        raise ValueError(f"not a duration: {value!r}")
    if isinstance(value, (int, float)):
        seconds = int(value)
    else:
        text = str(value).strip().lower()
        if text.isdigit():
            seconds = int(text)
        else:
            parts = re.fullmatch(r'(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?', text)
            if not text or not parts:
                raise ValueError(f"not a duration: {value!r} (use e.g. 90s, 30m, 2h, 1h30m)")
            d, h, m, s = (int(x or 0) for x in parts.groups())
            seconds = ((d * 24 + h) * 60 + m) * 60 + s
    if seconds < 0 or (seconds == 0 and not allow_zero):
        raise ValueError(f"a duration must be positive, not {value!r}")
    return seconds


IDENTIFIER = r'[A-Za-z_][A-Za-z0-9_]*'
MAX_ARRAY_TASKS = 10000


class ArraySpec(BaseModel):
    """
    A job array, worked out from the manifest's `array:` (see `array_spec`).

    Attributes:
        indices: the array task ids Slurm runs (SLURM_ARRAY_TASK_ID)
        params: for a parameter sweep, the parameters of each task, by index
        slurm: the value of sbatch --array, with the %limit when array_parallel is set
    """
    indices: List[int]
    params: Optional[Dict[int, Dict[str, Any]]] = None
    slurm: str

    @property
    def count(self) -> int:
        return len(self.indices)


def _expand_range(text: str) -> List[int]:
    """Slurm's --array syntax: '0-9', '1,3,5-7', '0-15:4'."""
    import re
    out: List[int] = []
    for part in text.replace(' ', '').split(','):
        m = re.fullmatch(r'(\d+)(?:-(\d+)(?::(\d+))?)?', part)
        if not m:
            raise ValueError(f"array: can't read {text!r}; use a count (8), a range "
                             f"('0-9', '1,3,5-7', '0-15:4') or parameters to sweep")
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) is not None else start
        step = int(m.group(3) or 1)
        if end < start or step < 1:
            raise ValueError(f"array: bad range {part!r} in {text!r}")
        out.extend(range(start, end + 1, step))
    return sorted(set(out))


def array_spec(value: Any, parallel: Optional[int] = None) -> Optional[ArraySpec]:
    """
    The job array a manifest asks for:

        array: 8                          # tasks 0-7
        array: "1-20:2"                   # Slurm's own range syntax
        array:                            # a sweep: every combination (here 6 tasks)
          lr: [0.1, 0.01]
          seed: [1, 2, 3]
        array:                            # a sweep: these combinations
          - {lr: 0.1, seed: 1}
          - {lr: 0.01, seed: 7}

    `parallel` caps how many tasks run at once (sbatch --array=...%N).
    """
    import itertools
    import re
    if value is None:
        if parallel is not None:
            raise ValueError("array_parallel is set but the job has no array")
        return None
    params = None
    if isinstance(value, bool):
        raise ValueError(f"array: not a count or range: {value!r}")
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        n = int(value)
        if n < 1:
            raise ValueError("array: needs at least one task")
        indices = list(range(n))
    elif isinstance(value, str):
        indices = _expand_range(value)
    elif isinstance(value, dict):
        if not value:
            raise ValueError("array: give at least one parameter to sweep")
        names = list(value)
        lists = []
        for name, values in value.items():
            if not isinstance(values, list) or not values:
                raise ValueError(f"array: parameter '{name}' needs a list of values, "
                                 f"e.g. {name}: [1, 2, 3]")
            lists.append(values)
        combos = [dict(zip(names, c)) for c in itertools.product(*lists)]
        params = dict(enumerate(combos))
        indices = list(params)
    elif isinstance(value, list):
        if not value or not all(isinstance(v, dict) and v for v in value):
            raise ValueError("array: a list must hold one mapping of parameters per task")
        params = dict(enumerate(dict(v) for v in value))
        indices = list(params)
    else:
        raise ValueError(f"array: can't read {value!r}")
    for combo in (params or {}).values():
        for name, v in combo.items():
            if not re.fullmatch(IDENTIFIER, str(name)):
                raise ValueError(f"array: parameter name {name!r} must be a letter or _ "
                                 f"followed by letters, digits or _")
            if not isinstance(v, (str, int, float, bool)) and v is not None:
                raise ValueError(f"array: parameter '{name}' must be a string, number or "
                                 f"boolean, not {v!r}")
    if len(indices) > MAX_ARRAY_TASKS:
        raise ValueError(f"array: {len(indices)} tasks is more than {MAX_ARRAY_TASKS}")
    if isinstance(value, str) and not value.strip().isdigit():
        slurm = value.replace(' ', '')
    elif params is None:
        slurm = f"0-{len(indices) - 1}"
    else:
        slurm = f"0-{len(indices) - 1}"
    if parallel is not None:
        if parallel < 1:
            raise ValueError("array_parallel must be at least 1")
        slurm += f"%{int(parallel)}"
    return ArraySpec(indices=indices, params=params, slurm=slurm)


class ContainerSpec(BaseModel):
    """
    Run the job's script in a container with Apptainer (or Singularity).

    Attributes:
        image: a .sif file on the cluster, or any URI Apptainer reads
            (docker://python:3.12, oras://..., library://...)
        bind: extra folders to bind: '/scratch' or '/data:/data:ro'. The script's
            folder, the Lux root and Apptainer's defaults (home, the working
            directory, /tmp) are bound already.
        gpu: pass the node's NVIDIA GPUs through (--nv)
        options: more `apptainer exec` options, e.g. ['--cleanenv']
    """
    model_config = ConfigDict(extra='forbid')
    image: str
    bind: Optional[List[str]] = None
    gpu: bool = False
    options: Optional[List[str]] = None


class LuxOutput(BaseModel):
    """
    A data output a job produces through Lux.

    Attributes:
        kind: 'table' (Arrow/Parquet) or 'blob' (any files)
        format: for tables, 'parquet' (default) or 'arrow' (IPC, fastest reads)
    """
    kind: Literal['table', 'blob'] = 'table'
    format: Optional[Literal['parquet', 'arrow']] = None

class JobOptions(SlurmSubmit):
    """
    Job options schema for job manifest. Extends SlurmSubmit which
    provides attributes corresponding to sbatch options in SLURM. 
    
      
    Attributes:
        name: job name as it will appear in SLURM queue (the __root__ key of a
            given Job is usually set internally as the job name when parsing a manifest)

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

        retries: how many more times to run the script when it fails, inside the
            same Slurm job (default 0). Outputs of a failed attempt are removed
            before the next one.

        retry_delay: wait between attempts: seconds, or '30s', '5m', '1h'
            (default 30s).

        timeout: stop one attempt after this long ('90s', '30m', '2h', '1h30m', or
            seconds) and count it as failed (exit 124). Slurm's `time_limit` still
            caps the whole job, every attempt included.

        array: run the job as a Slurm job array: a count (8), a range ('1-20:2'),
            or parameters to sweep (`{lr: [0.1, 0.01], seed: [1, 2]}`, every
            combination, or a list of mappings). See `array_spec`.

        array_parallel: at most this many array tasks at once.

        container: run the script in this image with Apptainer: an image
            ('docker://python:3.12' or a .sif path) or a `ContainerSpec` mapping.
    """
    name: Optional[str] = None
    env_modules: Optional[List[str]] = None
    env_extra: Optional[Dict[str, Any]] = None
    job_script: Optional[str] = None
    job_script_args: Optional[List[str]] = None
    command: Optional[str] = None
    dependencies: Optional[Dict[DependencyType, Union[str, List[str]]]] = None
    inputs: Optional[Dict[str, str]] = None
    outputs: Optional[Dict[str, Optional[LuxOutput]]] = None
    retries: Optional[int] = None
    retry_delay: Optional[Union[int, str]] = None
    timeout: Optional[Union[int, str]] = None
    array: Optional[Union[int, str, Dict[str, List[Any]], List[Dict[str, Any]]]] = None
    array_parallel: Optional[int] = None
    container: Optional[Union[str, ContainerSpec]] = None

    @field_validator('container')
    @classmethod
    def container_image(cls, v):
        if isinstance(v, str):
            if not v.strip():
                raise ValueError('container: give an image, e.g. docker://python:3.12')
            return ContainerSpec(image=v.strip())
        return v

    @field_validator('array', mode='before')
    @classmethod
    def array_readable(cls, v):
        array_spec(v)                     # fail early with a clear message
        return v

    @field_validator('retries')
    @classmethod
    def retries_not_negative(cls, v):
        if v is not None and not 0 <= v <= 20:
            raise ValueError('retries must be between 0 and 20')
        return v

    @field_validator('retry_delay')
    @classmethod
    def delay_in_seconds(cls, v):
        return None if v is None else parse_duration(v, allow_zero=True)

    @field_validator('timeout')
    @classmethod
    def timeout_in_seconds(cls, v):
        return None if v is None else parse_duration(v)

    @field_validator('job_script')
    @classmethod
    def expand_home_shortcut(cls, v):
        if v is not None:
            if v.startswith('~'):
                ppath = Path(v)
                return str(ppath.expanduser())
            else:
                return v
        else:
            return v


# options that catena handles itself; the rest are sbatch options
EXT_OPTS = ['env_modules', 'job_script', 'env_extra', 'job_script_args',
            'command', 'dependencies', 'inputs', 'outputs',
            'retries', 'retry_delay', 'timeout', 'array', 'array_parallel', 'container']


class JobDefinition(JobOptions):
    """
    Local job definition that extends JobOptions as well as provides
    a field, job, for referencing global JobOptions (using YML
    anchors/aliases)

    Attributes:

        job: global job options parsed from YML anchors/aliases. Ultimately local
            and global job options are combined when defining a given Job to be 
            submitted to a SLURM cluster, with local job options taking precendence
            over global

    """
    job: Optional[JobOptions] = None



class Job(RootModel[Dict[str, JobDefinition]]):
    model_config = ConfigDict(coerce_numbers_to_str=True)
    pass


class SnapshotSpec(BaseModel):
    """
    The run's code snapshot (catena.lib.snapshot).

    Attributes:
        enabled: false runs without one (default true)
        max_mb: refuse code bigger than this (default $CATENA_SNAPSHOT_MAX_MB, else 50)
        exclude: more .gitignore-style patterns to leave out
    """
    model_config = ConfigDict(extra='forbid')
    enabled: bool = True
    max_mb: Optional[float] = Field(default=None, gt=0)
    exclude: List[str] = []


class OptimizeSpec(BaseModel):
    """
    Insights for the pipeline (catena.insights): what catena recommends from the
    runs so far, and whether it applies the recommendations itself.

    `optimize: auto` is short for `optimize: {mode: auto}`.

    Attributes:
        mode: off (nothing), suggest (the default: recommendations in `catena
            insights` and the app; applied only when someone applies one) or auto
            (memory, time limit and CPUs applied at submit, within the cluster's
            limits, never below the highest peak seen)
        window: how many recent runs of a job its recommendations look at
        min_runs: completed runs needed before memory, time or CPUs are recommended
        percentile: the percentile of peak memory and elapsed time to start from
        memory_headroom: added to that peak memory (0.2 is 20%)
        time_headroom: added to that elapsed time
        cpu_low: CPU efficiency under this means fewer CPUs would do
        cpu_high: CPU efficiency over this means more CPUs might help (flagged only)
        oom_factor: after an out-of-memory end, at least the request times this
        timeout_factor: after a timeout, the limit times this
        min_change: smaller changes than this (0.1 is 10%) aren't worth recommending
        size_factor: a job whose input grew or shrank more than this many times
            starts a new history, as does one whose code changed
        memory_step_mb: memory recommendations are rounded up to a multiple of this
        array_target_minutes: array parallelism is sized so the array takes about this
    """
    model_config = ConfigDict(extra='forbid')
    mode: str = 'suggest'
    window: int = Field(default=20, ge=1, le=500)
    min_runs: int = Field(default=3, ge=1)
    percentile: float = Field(default=95, gt=0, le=100)
    memory_headroom: float = Field(default=0.2, ge=0)
    time_headroom: float = Field(default=0.3, ge=0)
    cpu_low: float = Field(default=0.5, gt=0, lt=1)
    cpu_high: float = Field(default=0.9, gt=0, le=1)
    oom_factor: float = Field(default=1.25, ge=1)
    timeout_factor: float = Field(default=2.0, ge=1)
    min_change: float = Field(default=0.1, ge=0)
    size_factor: float = Field(default=2.0, gt=1)
    memory_step_mb: int = Field(default=256, ge=1)
    array_target_minutes: float = Field(default=60, gt=0)

    @field_validator('mode')
    @classmethod
    def known_mode(cls, v):
        if v not in ('off', 'suggest', 'auto'):
            raise ValueError(f"optimize mode must be off, suggest or auto, not '{v}'")
        return v


class NotifySpec(BaseModel):
    """
    A webhook to call when a run ends.

    Attributes:
        url: where to POST; `${VAR}` is replaced from the environment of the catena
            process that sees the run end, so secrets stay out of the manifest
        on: which endings to send: completed, failed, cancelled (default: all)
        format: 'json' (everything, plus a `text` line), 'slack' ({"text": ...},
            also Mattermost and Teams workflows) or 'discord' ({"content": ...})
    """
    model_config = ConfigDict(extra='forbid')
    url: str
    on: List[Literal['completed', 'failed', 'cancelled']] = ['completed', 'failed', 'cancelled']
    format: Literal['json', 'slack', 'discord'] = 'json'

    @model_validator(mode='before')
    @classmethod
    def yaml_on(cls, data):
        # YAML 1.1 reads a bare `on:` key as the boolean true
        if isinstance(data, dict) and True in data and 'on' not in data:
            data = {('on' if k is True else k): v for k, v in data.items()}
        return data

    @field_validator('url')
    @classmethod
    def http_url(cls, v):
        if not (v.startswith('http://') or v.startswith('https://') or v.startswith('${')):
            raise ValueError(f"notify url must start with https:// (or be ${{VAR}}), not {v!r}")
        return v


class JobManifest(ExtendedBaseModel):
    """
    Model for parsing job manifests: describes the expected layout of a job manifest
    and provides methods for returning job definitions that can be used to initialize
    a `slurmjobs` job instance (currently, SlurmJob)
      
    TODO: Add validator to ensure that depencies for a job do not list the job itself
          as a dependency.

    Attributes:
        job_options: section of YML job manifest for defining global job options as a list.
            Global job options are tagged using anchors and referenced within a given job's
            job definition, under the `job` field. All job options that 

        jobs:  list of instances of JobDefinition 

    """
    cluster_profile: str
    catena_config: Optional[str] = None     # default: $CATENA_HOME/conf.yml (~/.catena)
    version: Optional[str] = "1.0"
    lux_root: Optional[str] = None
    job_options: Optional[List[JobOptions]] = None
    jobs: Optional[List[Job]] = None
    notify: Optional[Union[NotifySpec, List[NotifySpec]]] = None
    snapshot: Optional[SnapshotSpec] = None
    # the pipeline's name, which insights group its runs by (default: the manifest's path)
    name: Optional[str] = None
    optimize: Optional[OptimizeSpec] = None

    @field_validator('optimize', mode='before')
    @classmethod
    def optimize_shorthand(cls, v):
        # `optimize: auto` (or off, suggest; YAML reads a bare off as false)
        if v is False:
            return {'mode': 'off'}
        return {'mode': v} if isinstance(v, str) else v

    def notifications(self) -> List[NotifySpec]:
        if self.notify is None:
            return []
        return self.notify if isinstance(self.notify, list) else [self.notify]


    def expand_jobs(self) -> List[JobDefinition]:
        """
        Return one flat `JobDefinition` per job. Options set on the job itself
        override the global options it references through `job: *anchor`.
        The returned definition carries the catena options (`job_script`,
        `env_modules`, `inputs`, ...) at the top level and only sbatch options
        in its `job` field, ready to be passed to a `SlurmJob`.
        """
        definitions = []
        for jobblock in self.jobs or []:
            for jobname, jobdef in jobblock.root.items():
                merged: Dict[str, Any] = {}
                if jobdef.job is not None:
                    merged.update(jobdef.job.model_dump(exclude_unset=True))
                merged.update(jobdef.model_dump(exclude_unset=True, exclude={'job'}))
                merged['name'] = jobname

                ext = {k: merged.pop(k) for k in EXT_OPTS if k in merged}
                definitions.append(JobDefinition(name=jobname, **ext,
                                                 job=JobOptions(**merged)))
        return definitions
