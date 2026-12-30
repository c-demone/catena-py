# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Submit limits on a multi-user server (catena.limits) and token files."""
import os
import time

import pytest

from catena import limits
from catena.limits import Limits
from catena.lib import credentials as creds

from conftest import make_jwt

fastapi = pytest.importorskip('fastapi')

from test_multiuser import as_, submit  # noqa: E402
from test_multiuser import multi, vault  # noqa: E402,F401  (fixtures used below)


# ---------- the rules ----------

def test_limits_validate_their_keys():
    with pytest.raises(ValueError, match="not 'ram'"):
        Limits(max={'ram': 1})
    with pytest.raises(ValueError, match='optimize.cpus'):
        Limits(optimize={'cpus': {'top': 2}})
    with pytest.raises(ValueError, match='unknown accounts'):
        Limits.from_dict({'accounts': ['x']})
    assert Limits.from_dict({'clusters': 'hpc'}).clusters == ['hpc']


def test_several_roles_get_the_most_generous():
    small = Limits(clusters=['hpc'], partitions=['debug'], max={'cpus': 4, 'memory_mb': 8000},
                   optimize={'memory_mb': {'max': 4000, 'min': 512}})
    big = Limits(clusters=['hpc', 'gpu'], partitions=['debug', 'cpu'],
                 max={'cpus': 64, 'memory_mb': 64000, 'gpus': 2},
                 optimize={'memory_mb': {'max': 32000, 'min': 256}})
    both = limits.combine([small, big, None])
    assert both.clusters == ['gpu', 'hpc'] and both.partitions == ['cpu', 'debug']
    # gpus: small leaves it unset, so it isn't limited at all
    assert both.max == {'cpus': 64, 'memory_mb': 64000}
    assert both.optimize == {'memory_mb': {'max': 32000, 'min': 256}}
    # a role without limits lifts them all
    assert limits.combine([small, Limits()]).unlimited
    assert limits.combine([None, None]) is None


def test_tuning_stays_inside_both_bounds():
    cluster = {'memory_mb': {'min': 512, 'max': 192000}, 'cpus': {'max': 64}}
    user = {'memory_mb': {'max': 64000}, 'time_minutes': {'max': 600}}
    assert limits.tightest(cluster, user, None) == {
        'memory_mb': {'min': 512, 'max': 64000}, 'cpus': {'max': 64},
        'time_minutes': {'max': 600}}


def test_gpus_from_gres_and_tres():
    assert limits.gpus({'gres': 'gpu:2'}) == 2
    assert limits.gpus({'gres': 'gpu:a100:4,tmpdisk:10'}) == 4
    assert limits.gpus({'tres_per_node': 'gres/gpu:1'}) == 1
    assert limits.gpus({'gres': 'gpu'}) == 1
    assert limits.gpus({'gres': 'tmpdisk:10'}) == 0


def test_check_job():
    lim = Limits(partitions=['cpu'], max={'cpus': 8, 'memory_mb': 16384, 'time_minutes': 60,
                                          'nodes': 1, 'gpus': 0})
    ok = {'partition': 'cpu', 'cpus_per_task': 8, 'memory_per_node': '16G',
          'time_limit': '01:00:00', 'nodes': 1}
    from catena.insights import requested_from
    assert limits.check_job(lim, 'a', ok, requested_from(ok)) == []
    bad = {'partition': 'gpu', 'cpus_per_task': 16, 'memory_per_cpu': '4G',
           'time_limit': '2-00:00:00', 'nodes': '1-4', 'gres': 'gpu:1'}
    problems = limits.check_job(lim, 'a', bad, requested_from(bad))
    assert len(problems) == 6
    assert "a: partition gpu isn't one of yours (allowed: cpu)" in problems
    assert 'a: memory 65536 MB is over your limit of 16384 MB' in problems
    assert 'a: time_limit 2880 minutes is over your limit of 60 minutes' in problems
    assert 'a: nodes 4 is over your limit of 1' in problems
    # no partition, memory or time: the cluster's defaults could be anything
    problems = limits.check_job(lim, 'b', {}, requested_from({}))
    assert problems == ['b: name a partition (allowed: cpu)',
                        'b: set memory (your limit is 16384 MB)',
                        'b: set time_limit (your limit is 60 minutes)']
    assert limits.check_job(None, 'b', {}, {}) == []


# ---------- on the server ----------

ROLE_LIMITS = {
    'alice': Limits(clusters=['hpc'], partitions=['debug'], max={'cpus': 2}),
    'bob': Limits(clusters=['mine']),
}


@pytest.fixture
def limited(multi):
    from catena.server.app import POLICY
    POLICY['limits'] = lambda p: ROLE_LIMITS.get(p.name)
    yield multi
    POLICY['limits'] = None


def test_submit_inside_the_limits(limited, fake_cluster, tmp_path):
    r = limited.post('/api/v1/runs', json={}, **as_('alice'))     # (sanity: validation)
    assert r.status_code == 422
    from conftest import write_manifest
    from test_pipeline import PIPELINE, scripts
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE, name='ok.yml')
    r = limited.post('/api/v1/runs', json={'path': str(path), 'run_id': 'ok', 'cluster': 'hpc',
                                           'partition': 'debug', 'lux_root': None},
                     **as_('alice'))
    assert r.status_code == 201, r.text
    assert {b['job']['partition'] for b in fake_cluster.requests} == {'debug'}
    me = limited.get('/api/v1/me', **as_('alice')).json()
    assert me['limits']['partitions'] == ['debug'] and me['limits']['max'] == {'cpus': 2}
    # an admin (no limits from the plug-in) sees none
    assert limited.get('/api/v1/me', **as_('admin')).json()['limits'] is None


def test_submit_over_the_limits_reaches_nothing(limited, fake_cluster, tmp_path):
    # no partition named: refused
    r = submit(limited, fake_cluster, tmp_path, 'alice', 'no-part')
    assert r.status_code == 403
    assert 'clean: name a partition (allowed: debug)' in r.json()['detail']
    # a cluster that isn't theirs
    r = submit(limited, fake_cluster, tmp_path, 'bob', 'wrong-cluster', cluster='hpc')
    assert r.status_code == 403 and "cluster 'hpc' isn't one of yours" in r.text
    assert not fake_cluster.requests                       # nothing reached Slurm
    assert limited.get('/api/v1/runs/no-part?refresh=false', **as_('alice')).status_code == 404


def test_too_many_cpus_is_refused(limited, fake_cluster, tmp_path):
    from conftest import write_manifest
    from test_pipeline import scripts
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, """
jobs:
  - clean:
      job_script: clean.py
      job: {cpus_per_task: 8, partition: debug}
""", name='big.yml')
    r = limited.post('/api/v1/runs', json={'path': str(path), 'run_id': 'big', 'cluster': 'hpc',
                                           'lux_root': None}, **as_('alice'))
    assert r.status_code == 403
    assert 'cpus_per_task 8 is over your limit of 2' in r.json()['detail']
    assert not fake_cluster.requests


# ---------- operator tokens from files ----------

def test_token_from_a_file_is_read_again_when_renewed(fake_cluster, keychain, tmp_path,
                                                      monkeypatch):
    from catena.lib.slurmrest import load_profile
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "  remote:\n    backend: slurm\n    api_host: slurm.test\n"
                   "    api_version: '0.0.40'\n    auth: token\n")
    secret = tmp_path / 'slurm-token'
    secret.write_text(make_jwt('first') + '\n')
    monkeypatch.setenv('CATENA_TOKEN_REMOTE_FILE', str(secret))
    creds.reset()
    p = creds.provider_for('remote', load_profile(f'remote@{cfg}'))
    cred = p.credential()
    assert (cred.user, cred.source) == ('first', '$CATENA_TOKEN_REMOTE_FILE')

    # a sidecar rewrites the file: the next request uses the new token
    secret.write_text(make_jwt('second'))
    os.utime(secret, (time.time() + 5, time.time() + 5))
    assert p.credential().user == 'second'

    # the variable itself still comes first
    monkeypatch.setenv('CATENA_TOKEN_REMOTE', make_jwt('from-env'))
    creds.reset()
    assert creds.provider_for('remote', load_profile(f'remote@{cfg}')).credential().user \
        == 'from-env'


def test_token_file_near_expiry_is_read_again(fake_cluster, keychain, tmp_path, monkeypatch):
    from catena.lib.slurmrest import load_profile
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "  remote:\n    backend: slurm\n    api_host: slurm.test\n"
                   "    api_version: '0.0.40'\n    auth: token\n")
    secret = tmp_path / 'slurm-token'
    secret.write_text(make_jwt('old', exp_in=30))         # inside the renew margin
    monkeypatch.setenv('CATENA_TOKEN_REMOTE_FILE', str(secret))
    creds.reset()
    p = creds.provider_for('remote', load_profile(f'remote@{cfg}'))
    assert p.credential().user == 'old'                   # still valid: used
    mtime = secret.stat().st_mtime
    secret.write_text(make_jwt('new', exp_in=3600))
    os.utime(secret, (mtime, mtime))                      # same mtime: only expiry tells
    assert p.credential().user == 'new'


def test_missing_token_file_names_the_variable(fake_cluster, keychain, tmp_path, monkeypatch):
    from catena.lib.slurmrest import load_profile
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "  remote:\n    backend: slurm\n    api_host: slurm.test\n"
                   "    auth: token\n")
    monkeypatch.setenv('CATENA_TOKEN_REMOTE_FILE', str(tmp_path / 'nope'))
    creds.reset()
    with pytest.raises(creds.CredentialError, match=r'CATENA_TOKEN_REMOTE_FILE'):
        creds.provider_for('remote', load_profile(f'remote@{cfg}')).credential()


def test_a_users_tuning_bounds_are_kept(fake_cluster, tmp_path):
    """optimize: auto would cut memory to 2560 MB; this user's limits keep it at 4096 MB
    or more (and the cluster's optimize_limits still apply on top)."""
    from catena.jobs.factory import Manifest
    from catena.store import open_store
    from conftest import write_manifest
    from test_insights import OPT_PIPELINE, add_run
    (tmp_path / 'clean.py').write_text('print(1)\n')
    path = write_manifest(tmp_path, fake_cluster.config, OPT_PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='first').open()
    code = m.job_codes['clean']
    store = open_store()
    for i in range(3):
        add_run(store, f'h{i}', 1_000_000 + i, {'clean': {'code': code, 'mem': 16384,
                                                          'time': 240}}, pipeline='nightly')
    m = Manifest(str(path), _submit=False, run_id='tuned')
    m.limits = Limits(optimize={'memory_mb': {'min': 4096}})
    m.open()
    assert m.requested['clean']['tuned']['memory']['to'] == 4096
