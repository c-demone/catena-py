# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Shared fixtures. `fake_cluster` stands in for a Slurm cluster:

  * a catena config with one profile
  * an `scontrol` on PATH that prints a JWT
  * slurmrestd replaced by FakeSlurm, which runs each submitted script
    locally (in submission order) and honours afterok dependencies
"""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict

import pytest
import requests

import catena.lib.env as catena_env
from catena.lib import credentials, connection
from catena.jobs.slurm import SlurmJob


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


class FakeSlurm:
    """Minimal slurmrestd: POST job/submit, GET job/{id}, DELETE job/{id}."""

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.next_id = 100
        self.jobs: Dict[int, dict] = {}
        self.requests = []
        self.headers = []
        # faults for the next submits, in order (test plan E1): 'refuse' (the connection
        # fails before the request arrives), 'drop-answer' (the job is accepted, then the
        # connection drops before the answer leaves), or an HTTP status such as 503
        self.faults = []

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
        fault = self.faults.pop(0) if self.faults else None
        if fault == 'refuse':
            raise requests.exceptions.ConnectionError('Connection refused')
        if isinstance(fault, int):
            return FakeResponse({'errors': [{'error': 'unavailable'}]}, status=fault)
        response = self._accept(data, headers)
        if fault == 'drop-answer':
            raise requests.exceptions.ConnectionError(
                ('Connection aborted.', ConnectionResetError(104, 'Connection reset by peer')))
        return response

    def _accept(self, data, headers):
        import json
        body = json.loads(data)
        self.requests.append(body)
        self.headers.append(headers)
        job = body['job']
        script = job.get('script', body.get('script'))
        environment = job.get('environment') or {}
        if isinstance(environment, list):
            environment = dict(e.split('=', 1) for e in environment)

        jobid = self.next_id
        self.next_id += 1
        import time as _time
        record = {'name': job['name'], 'state': 'PENDING', 'body': body,
                  'submit': _time.time()}
        self.jobs[jobid] = record

        if self._deps_ok(job.get('dependency', '')):
            path = self.workdir / f"job-{jobid}.sh"
            path.write_text(script)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
            record['start'] = _time.time()
            if job.get('array'):
                from catena.executors.slurm import expand_tasks
                record['tasks'] = {}
                for i in expand_tasks(job['array']):
                    env = {**environment, 'SLURM_ARRAY_TASK_ID': str(i),
                           'SLURM_ARRAY_JOB_ID': str(jobid)}
                    proc = subprocess.run([str(path)], env=env, cwd=self.workdir,
                                          capture_output=True, text=True)
                    record['tasks'][i] = {'state': 'COMPLETED' if proc.returncode == 0 else 'FAILED',
                                          'returncode': proc.returncode}
                    self._write_logs(job, proc, jobid, i)
                codes = [t['returncode'] for t in record['tasks'].values()]
                record.update(state='COMPLETED' if not any(codes) else 'FAILED',
                              returncode=next((c for c in codes if c), 0), end=_time.time())
            else:
                proc = subprocess.run([str(path)], env=environment, cwd=self.workdir,
                                      capture_output=True, text=True)
                record.update(state='COMPLETED' if proc.returncode == 0 else 'FAILED',
                              returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr,
                              end=_time.time())
                self._write_logs(job, proc, jobid)
        return FakeResponse({'job_id': jobid, 'errors': []})

    @staticmethod
    def _write_logs(job, proc, jobid, task=None):
        """Write the logs where the job asked, like slurmstepd does."""
        for key, text in (('standard_output', proc.stdout), ('standard_error', proc.stderr)):
            target = job.get(key)
            if not target:
                continue
            target = target.replace('%j', str(jobid)).replace('%A', str(jobid))
            if task is not None:
                target = target.replace('%a', str(task))
            if Path(target).parent.is_dir():
                Path(target).write_text(text)

    accounting = True        # False: a cluster without slurmdbd
    slurm_users = None       # accounts the accounting API knows (None: everyone)

    def get(self, url, headers=None, **kw):
        if url.endswith('/openapi/v3'):
            return FakeResponse({'paths': {'/slurm/v0.0.40/ping/': {}, '/slurm/v0.0.41/ping/': {},
                                           '/slurmdb/v0.0.40/user/{name}': {}}})
        if url.rstrip('/').endswith('/ping'):
            return FakeResponse({'pings': [{'hostname': 'fake-ctl', 'pinged': 'UP'}]})
        if url.rstrip('/').endswith('/partitions'):
            return FakeResponse({'partitions': [{'name': 'debug'}, {'name': 'gpu'}]})
        if '/slurmdb/' in url and '/user/' in url:
            if not self.accounting:
                return FakeResponse(None, status=404)
            name = url.rstrip('/').split('/')[-1]
            known = self.slurm_users is None or name in self.slurm_users
            return FakeResponse({'users': [{'name': name}] if known else []})
        if url.rstrip('/').endswith('/jobs'):
            # every job the controller knows, as GET /slurm/vX/jobs answers
            return FakeResponse({'jobs': [
                {'job_id': jid, 'name': rec['name'], 'job_state': [rec['state']],
                 'comment': rec['body']['job'].get('comment'),
                 'array_job_id': {'set': True, 'infinite': False, 'number': 0}}
                for jid, rec in self.jobs.items()]})
        if url.rstrip('/').endswith('/nodes'):
            data = json.loads((Path(__file__).parent / 'data' / 'slurm-23.11-nodes.json').read_text())
            node = data['nodes'][0]
            node.update(name='fake-node', cpus=4, cpu_load=300, real_memory=8192,
                        free_mem={'set': True, 'infinite': False, 'number': 2048})
            return FakeResponse(data)
        jobid = int(url.rstrip('/').split('/')[-1])
        rec = self.jobs.get(jobid)
        if rec is None:
            return FakeResponse({'jobs': [], 'errors': [{'error': 'Invalid job id specified'}]})
        n = lambda v: {'set': v is not None, 'infinite': False, 'number': int(v or 0)}
        job = rec['body']['job']
        if rec.get('tasks') is not None:
            return self._array_get(url, jobid, rec, job, n)
        if '/slurmdb/' in url:
            if not self.accounting:
                return FakeResponse(None, status=404)
            return FakeResponse({'jobs': [{
                'job_id': jobid, 'name': rec['name'], 'nodes': 'fake-node',
                'state': {'current': [rec['state']], 'reason': 'None'},
                'time': {'submission': int(rec['submit']), 'start': int(rec.get('start', 0)),
                         'end': int(rec.get('end', 0)), 'elapsed': 1,
                         'total': {'seconds': 0, 'microseconds': 0}},
                'exit_code': {'return_code': n(rec.get('returncode')), 'status': ['SUCCESS']},
                'steps': [{'time': {'total': {'seconds': 1, 'microseconds': 500000}},
                           'tres': {'requested': {'max': [{'type': 'mem', 'count': 64 * 2**20}]}}}],
                'stdout_expanded': (job.get('standard_output') or '').replace('%j', str(jobid)),
            }]})
        return FakeResponse({'jobs': [{
            'job_id': jobid, 'name': rec['name'], 'job_state': [rec['state']],
            'state_reason': 'None', 'partition': 'debug', 'nodes': 'fake-node',
            'submit_time': n(rec['submit']), 'start_time': n(rec.get('start')),
            'end_time': n(rec.get('end')),
            'exit_code': {'return_code': n(rec.get('returncode')), 'signal': {'name': ''}},
            'standard_output': job.get('standard_output'),
            'standard_error': job.get('standard_error'),
            'user_name': 'tester'}]})

    def _array_get(self, url, jobid, rec, job, n):
        """A job array: one record per task, as slurmctld and slurmdbd return them."""
        if '/slurmdb/' in url:
            if not self.accounting:
                return FakeResponse(None, status=404)
            return FakeResponse({'jobs': [{
                'job_id': jobid * 1000 + i, 'array_job_id': n(jobid), 'array_task_id': n(i),
                'name': rec['name'], 'nodes': 'fake-node',
                'state': {'current': [t['state']], 'reason': 'None'},
                'time': {'submission': int(rec['submit']), 'start': int(rec['start']),
                         'end': int(rec['end']), 'elapsed': 1,
                         'total': {'seconds': 0, 'microseconds': 0}},
                'exit_code': {'return_code': n(t['returncode']), 'status': ['SUCCESS']},
                'steps': [{'time': {'total': {'seconds': 2, 'microseconds': 0}},
                           'tres': {'requested': {'max': [{'type': 'mem', 'count': (10 + i) * 2**20}]}}}],
                'stdout': job.get('standard_output'),
            } for i, t in rec['tasks'].items()]})
        return FakeResponse({'jobs': [{
            'job_id': jobid * 1000 + i, 'array_job_id': n(jobid), 'array_task_id': n(i),
            'name': rec['name'], 'job_state': [t['state']], 'state_reason': 'None',
            'partition': 'debug', 'nodes': 'fake-node',
            'submit_time': n(rec['submit']), 'start_time': n(rec['start']),
            'end_time': n(rec['end']),
            'exit_code': {'return_code': n(t['returncode']), 'signal': {'name': ''}},
            'standard_output': job.get('standard_output'),
            'standard_error': job.get('standard_error'), 'user_name': 'tester',
        } for i, t in rec['tasks'].items()]})

    def delete(self, url, headers=None, **kw):
        jobid = int(url.rstrip('/').split('/')[-1])
        self.jobs[jobid]['state'] = 'CANCELLED'
        for t in (self.jobs[jobid].get('tasks') or {}).values():
            t['state'] = 'CANCELLED'
        return FakeResponse({})


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path_factory):
    """Reset module-level state that leaks between tests."""
    credentials.reset()
    connection.reset()
    # the run store goes to a temporary folder, never ~/.catena
    monkeypatch.setenv('CATENA_HOME', str(tmp_path_factory.mktemp('catena-home')))
    for key in [k for k in os.environ if k.startswith('CATENA_TOKEN_')] + ['SLURM_JWT']:
        monkeypatch.delenv(key, raising=False)
    SlurmJob._state = {}
    import catena.runs
    catena.runs._ADOPT_ASKED.clear()             # when each run last looked for tags
    for key in [k for k in os.environ if k.startswith('LUX_')]:
        monkeypatch.delenv(key)
    yield
    catena_env.CONTEXT_ROOT = None
    catena_env.MAIN_MANIFEST = None


# ---------- the run store on Postgres ----------
#
# With $CATENA_TEST_POSTGRES set to a postgresql:// URL, every test that opens the run
# store with open_store() uses that database instead of a SQLite file, through
# catena-enterprise's PostgresStore (team servers' store). CI's postgres job sets it.
# The tables (but schema_migrations) are emptied before each test, so each starts with
# an empty store, as on SQLite. Tests that make a RunStore(path) themselves still test SQLite, and a test
# marked @pytest.mark.sqlite_only is skipped on Postgres.

POSTGRES = os.environ.get('CATENA_TEST_POSTGRES')


@pytest.fixture(autouse=True)
def postgres_store(request, monkeypatch, clean_state):
    if not POSTGRES:
        yield
        return
    if request.node.get_closest_marker('sqlite_only'):
        pytest.skip('only applies to the SQLite store')
    from catena.store import open_store
    monkeypatch.setenv('CATENA_STORE', POSTGRES)
    store = open_store()        # needs catena-enterprise installed; says so if it isn't
    # every table but schema_migrations, which records the schema itself (emptying it
    # would make the next store opened run every migration again)
    tables = [r['tablename'] for r in store._q(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
        if r['tablename'] != 'schema_migrations']
    store._q(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
    yield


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

    fake.config = config
    fake.tmp = tmp_path
    return fake


def write_manifest(tmp_path: Path, config: Path, body: str, name='pipeline.yml') -> Path:
    path = tmp_path / name
    path.write_text(f"version: 1.0\ncluster_profile: test\ncatena_config: {config}\n"
                    f"lux_root: {tmp_path / 'lux'}\n{body}")
    return path


class MemoryKeyring:
    """In-memory stand-in for the OS keychain (keyring backend)."""
    priority = 1

    def __init__(self):
        self.store = {}

    def get_password(self, service, user):
        return self.store.get((service, user))

    def set_password(self, service, user, password):
        self.store[(service, user)] = password

    def delete_password(self, service, user):
        if (service, user) not in self.store:
            import keyring.errors
            raise keyring.errors.PasswordDeleteError(user)
        del self.store[(service, user)]


@pytest.fixture
def keychain(monkeypatch):
    import keyring
    ring = MemoryKeyring()
    monkeypatch.setattr(keyring, 'get_password', ring.get_password)
    monkeypatch.setattr(keyring, 'set_password', ring.set_password)
    monkeypatch.setattr(keyring, 'delete_password', ring.delete_password)
    return ring


def make_jwt(user='alice', exp_in=3600, **extra):
    """An unsigned JWT shaped like Slurm's (claims: sun, exp, iat)."""
    import base64, json, time
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()
    claims = {'sun': user, 'iat': int(time.time())}
    if exp_in is not None:
        claims['exp'] = int(time.time()) + exp_in
    claims.update(extra)
    return f"{enc({'alg': 'HS256', 'typ': 'JWT'})}.{enc(claims)}.signature"
