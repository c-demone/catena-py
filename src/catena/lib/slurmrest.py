"""
Small slurmrestd client for things that don't need a full SlurmJob:
reading job state and cancelling jobs of a recorded run (`catena status`).
"""
import os
import pwd
import subprocess
import time
from typing import Any, Dict, Optional

import requests

from ..models import CatenaConfig


def parse_job_state(data: Dict[str, Any]) -> Optional[str]:
    """
    Extract the job state from a GET /job/{id} response body. Handles both
    the old shape ("job_state": "RUNNING") and v0.0.39+ ("job_state": ["RUNNING"]).
    """
    jobs = data.get('jobs') or []
    if not jobs:
        return None
    state = jobs[0].get('job_state')
    if isinstance(state, list):
        state = state[0] if state else None
    return state


def load_profile(profile: str):
    """'name' or 'name@/path/to/conf.yml' -> cluster profile"""
    if '@' in profile:
        name, path = profile.split('@', 1)
        return CatenaConfig.read(path).get_profile(name)
    return CatenaConfig.read().get_profile(profile)


class SlurmREST:

    def __init__(self, profile: str, lifespan: int = 3600,
                 user: Optional[str] = None):
        self.profile = load_profile(profile)
        self.user = user or pwd.getpwuid(os.getuid()).pw_name
        self.lifespan = lifespan
        self.base = (f"{self.profile.api_proto}://{self.profile.api_host}:"
                     f"{self.profile.api_port}/slurm/v{self.profile.api_version}")
        self._token: Optional[str] = None
        self._token_time = 0.0

    def token(self) -> str:
        """JWT from `scontrol token`, renewed shortly before it expires."""
        if self._token is None or time.time() - self._token_time > self.lifespan - 60:
            out = subprocess.run(['scontrol', 'token', f'lifespan={self.lifespan}'],
                                 capture_output=True, text=True, check=True).stdout
            self._token = out.strip().split('=', 1)[-1]
            self._token_time = time.time()
        return self._token

    def headers(self) -> Dict[str, str]:
        return {
            'Content-Type': 'application/json',
            'X-SLURM-USER-NAME': self.user,
            'X-SLURM-USER-TOKEN': self.token(),
        }

    def job_state(self, jobid) -> Optional[str]:
        response = requests.get(f"{self.base}/job/{jobid}", headers=self.headers())
        return parse_job_state(response.json())

    def cancel(self, jobid) -> None:
        requests.delete(f"{self.base}/job/{jobid}", headers=self.headers())
