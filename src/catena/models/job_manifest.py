# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from pydantic import BaseModel, validator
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
    """
    name: Optional[str]
    env_modules: Optional[List[str]] = None
    env_extra: Optional[Dict[str, Any]] = None
    job_script: Optional[str]
    job_script_args: Optional[List[str]] = None
    command: Optional[str]
    dependencies: Optional[Dict[DependencyType, Union[str, List[str]]]]
    inputs: Optional[Dict[str, str]] = None
    outputs: Optional[Dict[str, Optional[LuxOutput]]] = None

    @validator('job_script')
    def expand_home_shortcut(cls, v):
        if v is not None:
            if v.startswith('~'):
                ppath = Path(v)
                return str(ppath.expanduser())
            else:
                return v
        else:
            return v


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
    job: Optional[JobOptions]



class Job(BaseModel):
    __root__: Dict[str, JobDefinition]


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
    catena_config: Optional[str] = str(Path().home() / '.catena/conf.yml')
    version: Optional[str] = "1.0"
    lux_root: Optional[str] = None
    job_options: Optional[List[JobOptions]]
    jobs: Optional[List[Job]]
    
    class Config:
        """
        `JobManifest` model `Config` sub-class: can be accessed internally
        as `self.Config` or `JobManifest.Config`. The config class of a Pydantic model is also
        passed as a kwarg to validators and acts as a useful means of 
        storing external variables that are accesible to field 
        validators.

        Attributes:
            ext_opts: extra job options that are separate from SLURM job options.
                This difference is abstracted to the user, but is managed
                internally.
        """
        ext_opts: list = ['env_modules', 
                          'job_script',
                          'env_extra',
                          'job_script_args',
                          'command',
                          'dependencies',
                          'inputs',
                          'outputs']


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
            for jobname, jobdef in jobblock.__root__.items():
                merged: Dict[str, Any] = {}
                if jobdef.job is not None:
                    merged.update(jobdef.job.dict(exclude_unset=True))
                merged.update(jobdef.dict(exclude_unset=True, exclude={'job'}))
                merged['name'] = jobname

                ext = {k: merged.pop(k) for k in self.Config.ext_opts if k in merged}
                definitions.append(JobDefinition(name=jobname, **ext,
                                                 job=JobOptions(**merged)))
        return definitions
