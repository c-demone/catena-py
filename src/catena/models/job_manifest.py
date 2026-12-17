# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from pydantic import field_validator, BaseModel, ConfigDict, RootModel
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
            'retries', 'retry_delay', 'timeout']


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
