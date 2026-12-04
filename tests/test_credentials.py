# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import time

import pytest

from catena.__main__ import main
from catena.jobs.slurm import SlurmJob
from catena.lib import credentials as creds
from catena.lib.slurmrest import load_profile

from conftest import make_jwt


@pytest.fixture
def token_cluster(fake_cluster):
    """fake_cluster plus a second profile `remote` that uses auth: token."""
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "  remote:\n    backend: slurm\n    api_host: slurm.test\n"
                   "    api_version: '0.0.40'\n    auth: token\n")
    fake_cluster.remote = f'remote@{cfg}'
    return fake_cluster


def provider(profile):
    return creds.provider_for(profile.split('@')[0], load_profile(profile))


# ---------- tokens ----------

def test_jwt_claims_and_bad_tokens():
    assert creds.jwt_claims(make_jwt('bob'))['sun'] == 'bob'
    with pytest.raises(creds.CredentialError, match="doesn't look like"):
        creds.jwt_claims('not-a-jwt')


def test_token_lookup_order(token_cluster, keychain, monkeypatch):
    p = provider(token_cluster.remote)
    with pytest.raises(creds.CredentialError, match='catena login remote'):
        p.credential()

    monkeypatch.setenv('SLURM_JWT', make_jwt('from-slurm-jwt'))
    assert p.credential().user == 'from-slurm-jwt'

    creds.keychain_set('remote', make_jwt('from-keychain'))
    p = provider(token_cluster.remote)
    assert (p.credential().user, p.credential().source) == ('from-keychain', 'keychain')

    monkeypatch.setenv('CATENA_TOKEN_REMOTE', make_jwt('from-env'))
    creds.reset()
    cred = provider(token_cluster.remote).credential()
    assert (cred.user, cred.source) == ('from-env', '$CATENA_TOKEN_REMOTE')


def test_expired_token_is_refused(token_cluster, keychain):
    creds.keychain_set('remote', make_jwt(exp_in=-10))
    with pytest.raises(creds.CredentialError, match='expired'):
        provider(token_cluster.remote).credential()


def test_profile_user_overrides_token_user(token_cluster, keychain):
    cfg = token_cluster.config
    cfg.write_text(cfg.read_text() + "    user: svc-batch\n")
    creds.keychain_set('remote', make_jwt('alice'))
    assert provider(token_cluster.remote).credential().user == 'svc-batch'


def test_unknown_auth_is_rejected(fake_cluster):
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "    auth: magic\n")
    with pytest.raises(Exception, match="auth must be"):
        load_profile(f'test@{cfg}')


# ---------- scontrol ----------

def _counting_scontrol(fake_cluster):
    calls = fake_cluster.tmp / 'scontrol-calls'
    script = fake_cluster.tmp / 'bin' / 'scontrol'
    script.write_text(f'#!/bin/sh\necho x >> {calls}\necho SLURM_JWT=tok-$(wc -l < {calls} | tr -d " ")\n')
    return calls


def test_scontrol_token_shared_by_jobs_and_renewed(fake_cluster, tmp_path, monkeypatch):
    calls = _counting_scontrol(fake_cluster)
    script = tmp_path / 'a.sh'
    script.write_text('#!/bin/bash\ntrue\n')
    jobs = [SlurmJob(name=f'j{i}', profile=f'test@{fake_cluster.config}', job_script=str(script))
            for i in range(3)]
    assert {j.request_header()['X-SLURM-USER-TOKEN'] for j in jobs} == {'tok-1'}
    assert calls.read_text().count('x') == 1

    real = time.time
    monkeypatch.setattr(creds.time, 'time', lambda: real() + 7200)
    assert jobs[0].request_header()['X-SLURM-USER-TOKEN'] == 'tok-2'


def test_scontrol_missing_points_to_token_auth(fake_cluster, monkeypatch):
    monkeypatch.setenv('PATH', '/nonexistent')
    with pytest.raises(creds.CredentialError, match='auth: token'):
        provider(f'test@{fake_cluster.config}').credential()


# ---------- jobs and CLI ----------

def test_job_sends_stored_token_and_its_user(token_cluster, keychain, tmp_path):
    token = make_jwt('carol')
    creds.keychain_set('remote', token)
    script = tmp_path / 'a.sh'
    script.write_text('#!/bin/bash\ntrue\n')
    job = SlurmJob(name='a', profile=token_cluster.remote, job_script=str(script))
    job.submit()
    sent = token_cluster.headers[-1]
    assert sent['X-SLURM-USER-NAME'] == 'carol'
    assert sent['X-SLURM-USER-TOKEN'] == token
    assert 'Auth: token' in str(job) and token not in str(job)


@pytest.fixture
def out(monkeypatch):
    from io import StringIO
    from rich.console import Console
    import catena.__main__ as cli
    buf = StringIO()
    monkeypatch.setattr(cli, 'console', Console(file=buf, width=200, color_system=None))
    return buf


def test_login_logout(token_cluster, keychain, out, monkeypatch):
    import io
    token = make_jwt('dave')
    monkeypatch.setattr('sys.stdin', io.StringIO('SLURM_JWT=' + token + '\n'))
    assert main(['login', token_cluster.remote, '--stdin']) == 0
    assert 'saved for remote' in out.getvalue() and 'Slurm user dave' in out.getvalue()
    assert keychain.get_password('catena', 'remote') == token

    assert main(['logout', token_cluster.remote]) == 0
    assert keychain.get_password('catena', 'remote') is None


def test_login_rejects_garbage_and_expired(token_cluster, keychain, out, monkeypatch):
    import io
    monkeypatch.setattr('sys.stdin', io.StringIO('nope\n'))
    assert main(['login', token_cluster.remote, '--stdin']) == 1
    monkeypatch.setattr('sys.stdin', io.StringIO(make_jwt(exp_in=-5) + '\n'))
    assert main(['login', token_cluster.remote, '--stdin']) == 1
    assert keychain.store == {}


def test_login_warns_when_profile_uses_scontrol(fake_cluster, keychain, out, monkeypatch):
    import io
    monkeypatch.setattr('sys.stdin', io.StringIO(make_jwt() + '\n'))
    assert main(['login', f'test@{fake_cluster.config}', '--stdin']) == 0
    assert 'set auth: token' in out.getvalue()


def test_check_reports_missing_token(token_cluster, keychain, out):
    assert main(['check', '--cluster', token_cluster.remote]) == 1
    assert 'catena login remote' in out.getvalue()
