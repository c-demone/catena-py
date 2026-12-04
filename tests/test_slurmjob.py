# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import os

import pytest

from catena.jobs.slurm import SlurmJob
from catena.lib.slurmrest import parse_job_state


@pytest.fixture
def make_job(fake_cluster, tmp_path):
    script = tmp_path / 'hello.sh'
    script.write_text('#!/bin/bash\necho hello\n')

    def _make(name='hello', api=None, **kw):
        if api:
            cfg = tmp_path / f'conf-{api}.yml'
            cfg.write_text(fake_cluster.config.read_text().replace("'0.0.40'", f"'{api}'"))
            profile = f'test@{cfg}'
        else:
            profile = f'test@{fake_cluster.config}'
        return SlurmJob(name=name, profile=profile, job_script=str(script), **kw)
    return _make


def test_payload_new_api_matches_slurmrestd_0_0_40(make_job):
    # shape checked against a real slurmrestd 23.11 (API v0.0.40)
    body = make_job(env_extra={'FOO': 'bar'}).payload()
    assert body['script'].startswith('#!/usr/bin/env bash')
    assert body['job']['script'] == body['script']
    assert 'FOO=bar' in body['job']['environment']
    assert body['job']['current_working_directory']
    assert 'current_directory' not in body['job']


def test_command_only_job_gets_a_bash_script(fake_cluster):
    job = SlurmJob(name='cmd', profile=f'test@{fake_cluster.config}', command='echo hi')
    assert 'echo hi' in job.script
    assert job.script.startswith('#!')


def test_job_without_script_or_command_is_rejected(fake_cluster):
    with pytest.raises(ValueError, match='job_script or a command'):
        SlurmJob(name='empty', profile=f'test@{fake_cluster.config}')


def test_payload_old_api_unchanged(make_job):
    body = make_job(api='0.0.38').payload()
    assert body['script'].startswith('#!/usr/bin/env bash')
    assert body['job']['environment']['PATH']


def test_only_allowlisted_environment_is_forwarded(make_job, monkeypatch):
    monkeypatch.setenv('AWS_SECRET_ACCESS_KEY', 'shh')
    env = make_job().environment
    assert 'AWS_SECRET_ACCESS_KEY' not in env
    assert 'PATH' in env


def test_env_extra_append_prepend_replace(make_job, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', '/base')
    env = make_job(env_extra={'PYTHONPATH': ':/after', 'NUM': 3}).environment
    assert env['PYTHONPATH'] == '/base:/after'
    assert env['NUM'] == '3'
    env = make_job(env_extra={'PYTHONPATH': '/before:'}).environment
    assert env['PYTHONPATH'] == '/before:/base'


def test_modules_are_loaded_on_the_compute_node(make_job, monkeypatch):
    monkeypatch.setenv('LOADEDMODULES', '')
    job = make_job(env_modules=['R/4.3', 'gcc/12'])
    assert 'module load R/4.3 gcc/12' in job.script
    assert job.script.startswith('#!/bin/bash\n')        # not a login shell on-cluster
    assert os.environ['LOADEDMODULES'] == ''              # nothing loaded here


def test_remote_job_env_and_login_driver(make_job, monkeypatch):
    monkeypatch.setenv('PYTHONPATH', '/my/laptop')
    job = make_job(remote=True, env_extra={'PYTHONPATH': ':/after', 'NUM': 3})
    assert job.environment == {'PATH': '/usr/local/bin:/usr/bin:/bin', 'NUM': '3'}
    assert job.script.startswith('#!/bin/bash -l\n')
    assert "export NUM=3" in job.script and '/my/laptop' not in job.script


def test_depstr(make_job):
    a, b, c = make_job('a'), make_job('b'), make_job('c')
    c.depmap['afterok'] = [a, b]
    with pytest.raises(RuntimeError, match='parents not submitted'):
        c.depstr
    a.jobid, b.jobid = 11, 12
    c.depmap['afterany'] = [a]
    c.depmap['singleton']
    assert c.depstr == 'afterok:11:12,afterany:11,singleton'


def test_submit_sets_dependency_and_jobid(make_job, fake_cluster):
    a, b = make_job('a'), make_job('b')
    a.submit()
    b.depmap['afterok'] = [a]
    b.submit()
    assert a.jobid == 100 and b.jobid == 101
    assert fake_cluster.requests[1]['job']['dependency'] == 'afterok:100'
    assert 'dependency' not in fake_cluster.requests[0]['job']
    assert b.state() == 'COMPLETED'


def test_submit_error_is_raised(make_job, monkeypatch):
    import catena.jobs.slurm as slurm_module
    from conftest import FakeResponse
    monkeypatch.setattr(slurm_module.requests, 'post',
                        lambda *a, **k: FakeResponse({'errors': [{'error': 'bad partition'}]}, 400))
    with pytest.raises(RuntimeError, match='bad partition'):
        make_job().submit()


def test_monitor_returns_final_state(make_job):
    job = make_job()
    job.submit()
    assert job.monitor(poll_time=0) == 'COMPLETED'


@pytest.mark.parametrize('body, state', [
    ({'jobs': [{'job_state': 'RUNNING'}]}, 'RUNNING'),
    ({'jobs': [{'job_state': ['COMPLETED', 'REQUEUED']}]}, 'COMPLETED'),
    ({'jobs': [{'job_state': []}]}, None),
    ({'jobs': []}, None),
    ({}, None),
])
def test_parse_job_state(body, state):
    assert parse_job_state(body) == state


@pytest.mark.parametrize('filename, shebang', [
    ('t.sh', '#!/usr/bin/env bash'),
    ('t.py', '#!/usr/bin/env python3'),
    ('t.R', '#!/usr/bin/env Rscript'),
    ('t.jl', '#!/usr/bin/env julia'),
    ('t.m', '#!/bin/bash'),
])
def test_shebang_per_language(tmp_path, filename, shebang):
    from catena.lib.scripts import JobScript
    path = tmp_path / filename
    path.write_text('x = 1\n')
    assert JobScript(str(path)).shebang == shebang


def test_token_is_not_logged(make_job, capfd):
    make_job()
    assert 'test-token' not in capfd.readouterr().err


def test_manifest_working_directory_wins(make_job):
    body = make_job(current_directory='/scratch/run').payload()
    assert body['job']['current_working_directory'] == '/scratch/run'
