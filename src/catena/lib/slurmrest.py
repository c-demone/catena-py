# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Small slurmrestd client for things that don't need a full SlurmJob:
reading job state and cancelling jobs of a recorded run (`catena status`).
"""
from typing import Any, Dict, List, Optional

import requests

from ..models import CatenaConfig
from .credentials import provider_for
from .connection import endpoint_for


def parse_job_state(data: Dict[str, Any]) -> Optional[str]:
    """
    Extract the job state from a GET /job/{id} response body. Handles both
    the old shape ("job_state": "RUNNING") and v0.0.39+ ("job_state": ["RUNNING"]).
    """
    jobs = data.get('jobs') or []
    if not jobs:
        return None

    def one(job):
        state = job.get('job_state')
        if isinstance(state, list):
            state = state[0] if state else None
        return state
    first = jobs[0].get('array_job_id')
    if isinstance(first, dict):
        first = first.get('number') if first.get('set', True) else None
    if first:
        # a job array: one state for all its tasks (and its unstarted ones, PENDING)
        from ..executors.base import array_state
        return array_state([one(j) for j in jobs])
    return one(jobs[0])


def tag_for(run_id: str, job: str) -> str:
    """The tag catena puts in each job's Slurm `comment`: `catena:<run id>:<job name>`."""
    return f"catena:{run_id}:{job}"


def tagged_jobs(jobs: List[Dict[str, Any]], prefix: str) -> Dict[str, int]:
    """From a GET /jobs answer, the jobs whose comment starts with a catena tag under
    `prefix` ('catena:<run id>:'), as {job name: Slurm job id}. An array counts once,
    by its array job id. A comment the manifest set follows the tag after a space."""
    found: Dict[str, int] = {}
    for job in jobs or []:
        comment = (job.get('comment') or '').split(' ', 1)[0]
        if not comment.startswith(prefix):
            continue
        jid = job.get('array_job_id')
        if isinstance(jid, dict):
            jid = jid.get('number') if jid.get('set', True) else None
        found.setdefault(comment[len(prefix):], int(jid or job['job_id']))
    return found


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


def explain(error: Exception) -> str:
    """A connection error in a sentence, with the usual fix."""
    text = str(error)
    if 'CERTIFICATE_VERIFY_FAILED' in text:
        return ("the cluster's TLS certificate isn't trusted. Set tls_verify in the "
                "profile to your site's CA bundle (a .pem file).")
    if isinstance(error, requests.exceptions.ConnectionError):
        return f"can't connect to slurmrestd: {text.split('(Caused by')[-1].strip(' )')}"
    if isinstance(error, requests.exceptions.Timeout):
        return "slurmrestd didn't answer within 30 s"
    return text


def load_profile(profile: str):
    """'name' or 'name@/path/to/conf.yml' -> cluster profile"""
    from ..models.config import LOCAL, local_profile
    if '@' in profile:
        name, path = profile.split('@', 1)
        return CatenaConfig.read(path).get_profile(name)
    try:
        config = CatenaConfig.read()
    except FileNotFoundError:
        if profile == LOCAL:                  # the local executor needs no config
            return local_profile()
        raise
    return config.get_profile(profile)


class SlurmREST:

    def __init__(self, profile: str, user: Optional[str] = None, profile_obj=None):
        """`profile` names a cluster profile ('name' or 'name@conf.yml'); give
        `profile_obj` to use a definition that isn't saved (a connection test)."""
        self.profile = profile_obj if profile_obj is not None else load_profile(profile)
        self.profile_name = profile.split('@')[0]
        self.credentials = provider_for(self.profile_name, self.profile)
        self.user = user
        self.endpoint = endpoint_for(self.profile_name, self.profile)

    @property
    def base(self) -> str:
        return self.endpoint.base(self.profile.api_version)

    def headers(self) -> Dict[str, str]:
        headers = self.credentials.headers()
        if self.user:
            headers['X-SLURM-USER-NAME'] = self.user
        return headers

    def check(self) -> Dict[str, Any]:
        """
        Connection test: token, ping, and the API versions slurmrestd serves.
        Returns {'ok', 'versions', 'profile_version', 'controllers', 'error'}.
        """
        result: Dict[str, Any] = {'ok': False, 'versions': [], 'controllers': [],
                                  'profile_version': str(self.profile.api_version),
                                  'error': None}
        try:
            spec = requests.get(f"{self.endpoint.root()}/openapi/v3", headers=self.headers(),
                                **self.endpoint.request_kwargs())
            result['versions'] = served_versions(read_json(spec, self.profile.api_version))
            if result['profile_version'] not in result['versions']:
                return result
            ping = requests.get(f"{self.base}/ping", headers=self.headers(),
                                **self.endpoint.request_kwargs())
            pings = read_json(ping, self.profile.api_version).get('pings') or []
            result['controllers'] = [(p.get('hostname'), p.get('pinged') or p.get('responding'))
                                     for p in pings]
            result['ok'] = bool(pings) and result['profile_version'] in result['versions']
        except Exception as e:   # report, don't crash, a connection test
            result['error'] = explain(e)
        return result

    def job_state(self, jobid) -> Optional[str]:
        response = requests.get(f"{self.base}/job/{jobid}", headers=self.headers(),
                                **self.endpoint.request_kwargs())
        return parse_job_state(read_json(response, self.profile.api_version))

    def cancel(self, jobid) -> None:
        requests.delete(f"{self.base}/job/{jobid}", headers=self.headers(),
                        **self.endpoint.request_kwargs())
