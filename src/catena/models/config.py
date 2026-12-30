# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from pydantic import field_validator, ConfigDict, BaseModel, PrivateAttr, RootModel
from typing import List, Optional, Dict, Union
from rich import print
from pathlib import Path

from . import ExtendedBaseModel
from ..lib.yaml_loader import Loader, safe_loader

#TODO: Base Cluster class with ABC abstract methods
#class BaseCluster(ABC) -> SlurmCluster(BaseCluster, BaseModel)

class SlurmCluster(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)
    api_host: str
    api_proto: Optional[str] = 'http'
    api_version: Optional[str] = '0.0.40'
    api_port: Optional[str] = '6820'
    # credentials (catena.lib.credentials): 'scontrol' on the cluster,
    # 'token' anywhere else (`catena login <profile>`), 'oidc' for a slurmrestd
    # that accepts the organisation's single sign-on tokens (auth/jwt with jwks)
    auth: Optional[str] = 'scontrol'
    # with auth: oidc, the token claim that holds the Slurm user name; the part
    # before an '@' is used (alice@example.org -> alice)
    oidc_user_claim: Optional[str] = 'preferred_username'
    # Slurm user name sent with the token; default: the token's own user
    # ('token') or the local user ('scontrol')
    user: Optional[str] = None
    # multi-user catena serve (catena.identity): whose Slurm identity jobs run as.
    # 'shared' (default) the profile's own token; 'impersonate' the profile's token
    # belongs to a Slurm operator and catena sends the signed-in user's name with
    # it; 'per_user' each user's own token from the server's credential vault
    identity: Optional[str] = 'shared'
    # with identity: impersonate, check the user has a Slurm account before
    # submitting as them: 'auto' (when the cluster has accounting), 'always', 'never'
    verify_user: Optional[str] = 'auto'
    # lifespan in seconds of tokens catena asks scontrol for
    token_lifespan: Optional[int] = 7200
    # connection (catena.lib.connection): TLS verification (true, false or a
    # CA bundle path) and an optional ssh tunnel ('user@login-node')
    tls_verify: Optional[Union[bool, str]] = True
    ssh_tunnel: Optional[str] = None
    # reading logs and driver events of remote runs over ssh (default: ssh_tunnel)
    ssh_files: Optional[str] = None
    # remote mode: a folder on the cluster. When set, catena assumes it does
    # not share the cluster's filesystem: jobs start in work_dir, logs go to
    # log_dir (default work_dir) and Lux data to <work_dir>/lux by default
    work_dir: Optional[str] = None
    log_dir: Optional[str] = None
    # where jobs keep the data they hand each other (catena.lib.lux_backends):
    # 'local' (Lux Local, built in) or 'fabric' (Lux Fabric)
    lux_backend: Optional[str] = 'local'
    # limits on what `optimize: auto` may set on this cluster (catena.insights), e.g.
    # {memory_mb: {min: 512, max: 192000}, time_minutes: {max: 2880},
    #  cpus: {min: 1, max: 64}}. Set by whoever runs the cluster profile (on a team
    # server, an admin through PUT /clusters/{name}).
    optimize_limits: Optional[Dict[str, Dict[str, float]]] = None

    @field_validator('optimize_limits')
    @classmethod
    def known_limits(cls, v):
        for key, bounds in (v or {}).items():
            if key not in ('memory_mb', 'time_minutes', 'cpus'):
                raise ValueError(f"optimize_limits covers memory_mb, time_minutes and cpus, "
                                 f"not '{key}'")
            if set(bounds) - {'min', 'max'}:
                raise ValueError(f"optimize_limits.{key} takes min and max")
            if 'min' in bounds and 'max' in bounds and bounds['min'] > bounds['max']:
                raise ValueError(f"optimize_limits.{key}: min is above max")
        return v

    @field_validator('lux_backend')
    @classmethod
    def known_lux_backend(cls, v):
        from ..lib.lux_backends import NAMES
        if v is not None and v not in NAMES:
            raise ValueError(f"lux_backend must be one of {', '.join(NAMES)}, not '{v}'")
        return v

    @field_validator('auth')
    @classmethod
    def known_auth(cls, v):
        if v not in ('scontrol', 'token', 'oidc'):
            raise ValueError(f"auth must be 'scontrol', 'token' or 'oidc', not '{v}'")
        return v

    @field_validator('verify_user')
    @classmethod
    def known_verify_user(cls, v):
        if v not in ('auto', 'always', 'never'):
            raise ValueError(f"verify_user must be auto, always or never, not '{v}'")
        return v

    @field_validator('identity')
    @classmethod
    def known_identity(cls, v):
        from ..identity import IDENTITY_MODES
        if v not in IDENTITY_MODES:
            raise ValueError(f"identity must be one of {', '.join(IDENTITY_MODES)}, not '{v}'")
        return v


class ClusterDefinition(BaseModel):
    backend: Optional[str] = 'slurm'
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True,
                              coerce_numbers_to_str=True)
    _cluster: Optional[object] = PrivateAttr(default=None)

    def __init__(self, **kwargs):

        super().__init__(**kwargs)

        cluster_args = {k: v  for k, v in kwargs.items() if k not in type(self).model_fields}
        
        if self.backend == 'slurm':
            slurm_cluster = SlurmCluster(**cluster_args)
            for attr, val in slurm_cluster.model_dump().items():
                self.__dict__[attr] = val

            self._cluster = slurm_cluster
                

# a profile every catena has: run jobs on this machine (catena.executors.local)
LOCAL = 'local'


def local_profile() -> 'ClusterDefinition':
    profile = ClusterDefinition(backend='local')
    profile.__dict__['name'] = LOCAL
    return profile


class Cluster(RootModel[Dict[str, ClusterDefinition]]):
    """
    Cluster definition with dynamic root entry which corresponds
    to cluster profile name or key that it can be called by
    """


class CatenaConfig(ExtendedBaseModel):
    version: Optional[str] = 1.0
    clusters: Optional[Dict[str, ClusterDefinition]] = {}


    @classmethod
    def read(cls, path:Optional[str] = None):
        """
        Read configuration from specified yaml file
        """
        if path is None:
            from ..clusters import in_store, stored_config
            if in_store():                    # a team server's profiles (CATENA_CLUSTERS=store)
                return cls(**stored_config())
            from ..store import catena_home
            path = catena_home() / "conf.yml"
        
        if not Path(path).expanduser().is_file():
            raise FileNotFoundError(f"catena config not found: {path} "
                                    f"(see the docs: Guide → Command line)")
        path = Path(path).expanduser()
        
        # read manifest
        with open(path, 'r') as f:
            data = safe_loader(f, Loader=Loader)
        
        return cls(**data)


    def cluster_profiles(self):
        """
        Returns available cluster profiles defined in catena configuration
        file
        """
        return list(self.clusters.keys())


    def get_profile(self, name:str):
        """
        Return configuration properties for the named cluster profile
        """
        if name in self.clusters:
            profile = self.clusters.get(name)
            profile.__dict__['name'] = name
            return profile
        if name == LOCAL:
            return local_profile()

        raise ValueError(f"cluster profile '{name}' not found; "
                         f"available: {', '.join(self.cluster_profiles()) or 'none'}")