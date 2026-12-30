# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""Request bodies of the catena HTTP API."""
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field


class ManifestIn(BaseModel):
    """A manifest by path (on this machine) or as YAML text."""
    path: Optional[str] = None
    yaml: Optional[str] = None
    base_dir: Optional[str] = Field(None, description="folder scripts are relative to (with yaml)")
    cluster: Optional[str] = Field(None, description="cluster profile instead of the manifest's")
    lux_root: Optional[str] = None


class RunIn(ManifestIn):
    run_id: Optional[str] = None
    partition: Optional[str] = Field(
        None, description="Slurm partition for every job that doesn't name its own")
    only: Optional[List[str]] = Field(
        None, description="run only these jobs; the jobs they need are reused from `from_run`")
    downstream: bool = Field(False, description="with `only`: also run every job after them")
    from_run: Optional[str] = Field(
        None, description="reuse outputs of this run (id, prefix, or 'latest' for this "
                          "manifest) for the jobs that don't run")
    sample_mb: Optional[float] = Field(
        None, description="when `from_run` ran on a cluster and this run doesn't: copy a "
                          "sample of each output it reads, up to this many MB per output "
                          "(0 or less: the server's default)")


class RetryIn(BaseModel):
    """Run again what didn't complete in a run, reusing the jobs that did. The run's own
    manifest file is used unless a new `path` or the `yaml` text is given (a run
    submitted as YAML text needs it: the server doesn't keep that text)."""
    path: Optional[str] = Field(None, description="the manifest's path, if it moved since the run")
    yaml: Optional[str] = Field(None, description="the manifest as YAML text")
    base_dir: Optional[str] = Field(None, description="folder scripts are relative to (with yaml)")
    run_id: Optional[str] = Field(None, description="id for the new run")


class ApplyIn(BaseModel):
    """Which of a job's recommendations to keep applying at submit (all of memory, time
    and CPUs that have one when not given)."""
    kinds: Optional[List[str]] = Field(None, description="memory, time and/or cpus")


class GraphIn(BaseModel):
    graph: Dict[str, Any]


class SessionIn(BaseModel):
    cluster: str
    folder: Optional[str] = Field(None, description="folder code-server opens (default: work_dir or home)")
    partition: Optional[str] = None
    cpus: int = 2
    memory: str = '4G'
    hours: float = 4
    modules: List[str] = []
    account: Optional[str] = None




class MyClusterIn(BaseModel):
    """A user's own values for a shared cluster profile (team servers). Empty or
    missing clears that value."""
    work_dir: Optional[str] = None
    log_dir: Optional[str] = None
    ssh_files: Optional[str] = None
    ssh_tunnel: Optional[str] = None


class ClusterIn(BaseModel):
    """A cluster profile as the Clusters page sends it. Only `api_host` is required;
    everything else has catena's defaults (see Clusters & credentials)."""
    name: Optional[str] = None            # in the body for POST /clusters and /clusters/test
    api_host: str
    api_port: Optional[str] = None
    api_proto: Optional[str] = None
    api_version: Optional[str] = None
    auth: Optional[str] = None            # scontrol | token | oidc
    user: Optional[str] = None
    oidc_user_claim: Optional[str] = None
    identity: Optional[str] = None        # shared | impersonate | per_user
    verify_user: Optional[str] = None     # auto | always | never
    token_lifespan: Optional[int] = None
    tls_verify: Optional[Union[bool, str]] = None
    ssh_tunnel: Optional[str] = None
    ssh_files: Optional[str] = None
    work_dir: Optional[str] = None
    log_dir: Optional[str] = None

    def fields(self) -> Dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if k != 'name' and v is not None}


class TokenIn(BaseModel):
    token: str
