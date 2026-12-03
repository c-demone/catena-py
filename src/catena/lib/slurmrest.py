# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Small slurmrestd client for things that don't need a full SlurmJob:
reading job state and cancelling jobs of a recorded run (`catena status`).
"""
import os
import pwd
import subprocess
import time
from typing import Any, Dict, List, Optional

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


def read_json(response, api_version: str) -> Dict[str, Any]:
    """
    Body of a slurmrestd response. A non-JSON answer almost always means the
    URL is wrong for this slurmrestd, usually an api_version it doesn't serve.
    """
    try:
        return response.json()
    except ValueError:
        raise RuntimeError(
            f"slurmrestd answered HTTP {response.status_code} without JSON. "
            f"Check that it serves API v{api_version}: "
            f"`catena check` lists the versions it offers.") from None


def served_versions(openapi: Dict[str, Any]) -> List[str]:
    """API versions listed in slurmrestd's /openapi/v3 document, newest first."""
    found = set()
    for path in (openapi.get('paths') or {}):
        parts = path.split('/')
        if len(parts) > 2 and parts[1] == 'slurm' and parts[2].startswith('v'):
            found.add(parts[2][1:])
    return sorted(found, key=lambda v: tuple(int(x) for x in v.split('.')), reverse=True)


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

    def check(self) -> Dict[str, Any]:
        """
        Connection test: token, ping, and the API versions slurmrestd serves.
        Returns {'ok', 'versions', 'profile_version', 'controllers', 'error'}.
        """
        root = (f"{self.profile.api_proto}://{self.profile.api_host}:"
                f"{self.profile.api_port}")
        result: Dict[str, Any] = {'ok': False, 'versions': [], 'controllers': [],
                                  'profile_version': str(self.profile.api_version),
                                  'error': None}
        try:
            spec = requests.get(f"{root}/openapi/v3", headers=self.headers(), timeout=10)
            result['versions'] = served_versions(read_json(spec, self.profile.api_version))
            if result['profile_version'] not in result['versions']:
                return result
            ping = requests.get(f"{self.base}/ping", headers=self.headers(), timeout=10)
            pings = read_json(ping, self.profile.api_version).get('pings') or []
            result['controllers'] = [(p.get('hostname'), p.get('pinged') or p.get('responding'))
                                     for p in pings]
            result['ok'] = bool(pings) and result['profile_version'] in result['versions']
        except Exception as e:   # report, don't crash, a connection test
            result['error'] = str(e)
        return result

    def job_state(self, jobid) -> Optional[str]:
        response = requests.get(f"{self.base}/job/{jobid}", headers=self.headers())
        return parse_job_state(read_json(response, self.profile.api_version))

    def cancel(self, jobid) -> None:
        requests.delete(f"{self.base}/job/{jobid}", headers=self.headers())
