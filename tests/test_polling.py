# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Watching a run asks slurmctld once per poll for all its jobs, not once per job
(test plan E2: a 1,000-job run polled every 10 s used to ask about 200 times a second)."""
import catena.jobs.slurm as slurm_module
from catena import Manifest
from catena.runs import Run

from conftest import write_manifest

WIDE = "jobs:\n" + "".join(f"  - j{i}:\n      job_script: job.sh\n" for i in range(12))


def counting(fake, monkeypatch):
    calls = []
    real = fake.get

    def get(url, headers=None, **kw):
        calls.append(url)
        return real(url, headers=headers, **kw)
    monkeypatch.setattr(slurm_module.requests, 'get', get)
    import catena.executors.slurm as ex
    import catena.lib.slurmrest as rest
    monkeypatch.setattr(ex.requests, 'get', get)
    monkeypatch.setattr(rest.requests, 'get', get)
    return calls


def test_one_request_for_every_job_of_a_run(fake_cluster, tmp_path, monkeypatch):
    (tmp_path / 'job.sh').write_text('#!/bin/bash\ntrue\n')
    path = write_manifest(tmp_path, fake_cluster.config, WIDE)
    Manifest(str(path), _submit=False, run_id='wide').open().submit()
    for rec in fake_cluster.jobs.values():
        rec['state'] = 'RUNNING'                  # still going: refresh must ask
    calls = counting(fake_cluster, monkeypatch)
    states = Run.load('wide').refresh(events=False)
    assert set(states.values()) == {'RUNNING'}
    state_calls = [u for u in calls if '/job/' in u or u.rstrip('/').endswith('/jobs')]
    assert state_calls == [u for u in state_calls if u.rstrip('/').endswith('/jobs')]
    assert len(state_calls) == 1


def test_jobs_slurmctld_forgot_are_looked_up_one_by_one(fake_cluster, tmp_path, monkeypatch):
    (tmp_path / 'job.sh').write_text('#!/bin/bash\ntrue\n')
    path = write_manifest(tmp_path, fake_cluster.config, WIDE)
    Manifest(str(path), _submit=False, run_id='wide2').open().submit()
    for rec in fake_cluster.jobs.values():
        rec['state'] = 'RUNNING'
    fake_cluster.jobs[100]['state'] = 'COMPLETED'
    real = fake_cluster.get

    def forgetful(url, headers=None, **kw):
        r = real(url, headers=headers, **kw)
        if url.rstrip('/').endswith('/jobs'):
            r._payload['jobs'] = [j for j in r._payload['jobs'] if j['job_id'] != 100]
        return r
    monkeypatch.setattr(fake_cluster, 'get', forgetful)
    calls = counting(fake_cluster, monkeypatch)
    states = Run.load('wide2').refresh(events=False)
    assert states['j0'] == 'COMPLETED' and states['j1'] == 'RUNNING'
    assert any(u.endswith('/job/100') for u in calls)
    assert not any(u.endswith('/job/101') for u in calls)
