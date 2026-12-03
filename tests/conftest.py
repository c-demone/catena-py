# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Shared fixtures. `fake_cluster` stands in for a Slurm cluster:

  * a catena config with one profile
  * an `scontrol` on PATH that prints a JWT
  * slurmrestd replaced by FakeSlurm, which runs each submitted script
    locally (in submission order) and honours afterok dependencies
"""
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict

import pytest

import catena.lib.env as catena_env
from catena.jobs.slurm import SlurmJob


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload


class FakeSlurm:
    """Minimal slurmrestd: POST job/submit, GET job/{id}, DELETE job/{id}."""

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.next_id = 100
        self.jobs: Dict[int, dict] = {}
        self.requests = []

    def _deps_ok(self, dep: str) -> bool:
        if not dep:
            return True
        for clause in dep.split(','):
            dtype, *ids = clause.split(':')
            states = [self.jobs[int(i)]['state'] for i in ids]
            if dtype == 'afterok' and any(s != 'COMPLETED' for s in states):
                return False
        return True

    def post(self, url, data=None, headers=None, **kw):
        import json
        body = json.loads(data)
        self.requests.append(body)
        job = body['job']
        script = job.get('script', body.get('script'))
        environment = job.get('environment') or {}
        if isinstance(environment, list):
            environment = dict(e.split('=', 1) for e in environment)

        jobid = self.next_id
        self.next_id += 1
        record = {'name': job['name'], 'state': 'PENDING', 'body': body}
        self.jobs[jobid] = record

        if self._deps_ok(job.get('dependency', '')):
            path = self.workdir / f"job-{jobid}.sh"
            path.write_text(script)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
            proc = subprocess.run([str(path)], env=environment, cwd=self.workdir,
                                  capture_output=True, text=True)
            record.update(state='COMPLETED' if proc.returncode == 0 else 'FAILED',
                          returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
        return FakeResponse({'job_id': jobid, 'errors': []})

    def get(self, url, headers=None, **kw):
        jobid = int(url.rstrip('/').split('/')[-1])
        return FakeResponse({'jobs': [{'job_id': jobid,
                                       'job_state': [self.jobs[jobid]['state']]}]})

    def delete(self, url, headers=None, **kw):
        jobid = int(url.rstrip('/').split('/')[-1])
        self.jobs[jobid]['state'] = 'CANCELLED'
        return FakeResponse({})


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """Reset module-level state that leaks between tests."""
    SlurmJob._token_info = {}
    SlurmJob._state = {}
    for key in [k for k in os.environ if k.startswith('LUX_')]:
        monkeypatch.delenv(key)
    yield
    catena_env.CONTEXT_ROOT = None
    catena_env.MAIN_MANIFEST = None


@pytest.fixture
def fake_cluster(tmp_path, monkeypatch):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    scontrol = bindir / 'scontrol'
    scontrol.write_text('#!/bin/sh\necho SLURM_JWT=test-token\n')
    scontrol.chmod(0o755)
    # the job's python must be the test interpreter (it has lux + pyarrow)
    python = bindir / 'python'
    python.symlink_to(sys.executable)
    monkeypatch.setenv('PATH', f"{bindir}:{Path(sys.executable).parent}:{os.environ['PATH']}")
    # make `python3 -m lux` find the in-repo package inside jobs
    src = Path(__file__).resolve().parents[1] / 'src'
    monkeypatch.setenv('PYTHONPATH', str(src))

    config = tmp_path / 'conf.yml'
    config.write_text(
        "version: 1.0\n"
        "clusters:\n"
        "  test:\n"
        "    backend: slurm\n"
        "    api_host: slurm.test\n"
        "    api_version: '0.0.40'\n"
    )

    workdir = tmp_path / 'slurm'
    workdir.mkdir()
    fake = FakeSlurm(workdir)
    import catena.jobs.slurm as slurm_module
    monkeypatch.setattr(slurm_module.requests, 'post', fake.post)
    monkeypatch.setattr(slurm_module.requests, 'get', fake.get)
    monkeypatch.setattr(slurm_module.requests, 'delete', fake.delete)
    monkeypatch.setattr('catena.jobs.factory.RUNS_DIR', tmp_path / 'runs')

    fake.config = config
    fake.tmp = tmp_path
    return fake


def write_manifest(tmp_path: Path, config: Path, body: str, name='pipeline.yml') -> Path:
    path = tmp_path / name
    path.write_text(f"version: 1.0\ncluster_profile: test\ncatena_config: {config}\n"
                    f"lux_root: {tmp_path / 'lux'}\n{body}")
    return path
