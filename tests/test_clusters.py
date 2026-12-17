# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.6.2: managing cluster profiles over the API (catena-app's Clusters page),
the connection test, `auth: oidc`, and catena serve as catena-app's sidecar."""
import base64
import json
import time

import pytest
import yaml

from catena import identity
from catena.clusters import (ClusterError, delete_cluster, list_clusters, save_cluster,
                             store_token, validate)
from catena.clusters import test_cluster as connection_test
from catena.identity import Principal
from catena.lib import credentials
from catena.lib.credentials import CredentialError, provider_for
from catena.models.config import SlurmCluster

fastapi = pytest.importorskip('fastapi')
from fastapi.testclient import TestClient            # noqa: E402

from catena.server.app import create_app             # noqa: E402


def jwt(**claims):
    claims.setdefault('exp', time.time() + 3600)
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    return f'e30.{body}.sig'


@pytest.fixture
def keychain(monkeypatch):
    """An in-memory OS keychain."""
    store = {}
    monkeypatch.setattr(credentials, 'keychain_get', lambda p: store.get(p))

    def put(p, t):
        store[p] = t
        credentials.reset()

    monkeypatch.setattr(credentials, 'keychain_set', put)
    monkeypatch.setattr(credentials, 'keychain_delete', lambda p: store.pop(p, None) is not None)
    return store


# ---------- the config file ----------

def test_save_list_delete(tmp_path, keychain):
    conf = tmp_path / 'conf.yml'
    conf.write_text("# my clusters\nversion: 1.0\nclusters:\n  old:\n    api_host: o.example\n")
    save_cluster('lab', {'api_host': 'slurm.lab', 'auth': 'token', 'api_port': 443,
                         'work_dir': '/home/{user}/catena'}, conf, create=True)
    data = yaml.safe_load(conf.read_text())
    assert data['clusters']['old'] == {'api_host': 'o.example'}         # others kept
    assert data['clusters']['lab'] == {'backend': 'slurm', 'api_host': 'slurm.lab',
                                       'auth': 'token', 'api_port': '443',
                                       'work_dir': '/home/{user}/catena'}
    assert (tmp_path / 'conf.yml.bak').read_text().startswith('# my clusters')
    assert oct(conf.stat().st_mode & 0o777) == '0o600'
    with pytest.raises(ClusterError, match='already'):
        save_cluster('lab', {'api_host': 'x'}, conf, create=True)

    keychain['lab'] = jwt(sun='alice', exp=4102444800)
    listed = {c['name']: c for c in list_clusters(conf)}
    assert listed['lab']['credential'] == {'kind': 'token', 'stored': True,
                                           'expires': 4102444800, 'expired': False}
    assert listed['old']['credential']['kind'] == 'scontrol'
    assert delete_cluster('lab', conf) and 'lab' not in keychain
    assert not delete_cluster('lab', conf)


@pytest.mark.parametrize('fields, message', [
    ({'api_host': 'h', 'auth': 'kerberos'}, "auth must be"),
    ({'api_host': 'h', 'colour': 'blue'}, 'unknown field'),
    ({'auth': 'token'}, 'api_host'),
    ({'api_host': 'h', 'backend': 'k8s'}, 'slurm only'),
])
def test_bad_profiles_are_refused(fields, message):
    with pytest.raises(ClusterError, match=message):
        validate(fields)


def test_names(tmp_path):
    for bad in ('', '../x', 'has space', '-lead'):
        with pytest.raises(ClusterError, match='cluster name'):
            save_cluster(bad, {'api_host': 'h'}, tmp_path / 'c.yml')


def test_store_token(keychain):
    out = store_token('lab', f"SLURM_JWT={jwt(sun='alice', exp=4102444800)}\n")
    assert out == {'stored': True, 'expires': 4102444800} and keychain['lab'].startswith('e30.')
    with pytest.raises(CredentialError, match='expired'):
        store_token('lab', jwt(exp=1))


# ---------- the connection test ----------

def test_connection_test_passes(fake_cluster):
    fake_cluster.slurm_users = None
    result = connection_test('test', SlurmCluster(api_host='slurm.test'))
    assert result['ok'] and result['partitions'] == ['debug', 'gpu']
    assert [(s['step'], s['ok']) for s in result['steps']] == [
        ('Sign-in', True), ('Reach slurmrestd', True), ('API version', True),
        ('Controller', True), ('Slurm account', True), ('Partitions', True)]


def test_connection_test_suggests_a_version(fake_cluster):
    result = connection_test('test', SlurmCluster(api_host='slurm.test', api_version='0.0.44'))
    assert not result['ok'] and result['suggested_version'] == '0.0.41'
    assert result['steps'][-1]['detail'].endswith('use 0.0.41')


def test_connection_test_stops_at_the_sign_in(fake_cluster, keychain):
    result = connection_test('lab', SlurmCluster(api_host='slurm.test', auth='token'))
    assert result['steps'] == [{'step': 'Sign-in', 'ok': False,
                                'detail': result['steps'][0]['detail']}]
    assert 'catena login lab' in result['steps'][0]['detail']


def test_connection_test_unknown_account(fake_cluster):
    fake_cluster.slurm_users = {'someone-else'}
    result = connection_test('test', SlurmCluster(api_host='slurm.test'))
    assert not result['ok'] and result['steps'][-1]['step'] == 'Slurm account'


# ---------- auth: oidc ----------

def test_oidc_uses_the_stored_sign_in(fake_cluster, keychain):
    profile = SlurmCluster(api_host='slurm.test', auth='oidc')
    with pytest.raises(CredentialError, match='not signed in'):
        provider_for('lab', profile).credential()
    keychain['lab'] = jwt(preferred_username='alice@example.org')
    h = provider_for('lab', profile).headers()
    assert h['X-SLURM-USER-NAME'] == 'alice' and h['X-SLURM-USER-TOKEN'] == keychain['lab']
    keychain['lab'] = jwt(preferred_username='alice', exp=1)
    with pytest.raises(CredentialError, match='sign in again'):
        provider_for('lab', profile).credential()


def test_oidc_on_a_team_server_uses_each_users_sign_in(fake_cluster, keychain):
    profile = SlurmCluster(api_host='slurm.test', auth='oidc', oidc_user_claim='upn',
                           identity='impersonate')
    alice = Principal('alice', token=jwt(upn='asmith@corp.example'))
    with identity.acting_as(alice):
        cred = provider_for('hpc', profile).credential()
    assert (cred.user, cred.token, cred.source) == ('asmith', alice.token, 'your sign-in')
    assert 'token' not in repr(alice)


# ---------- the API ----------

@pytest.fixture
def api(tmp_path, fake_cluster, keychain):
    conf = tmp_path / 'server.yml'
    conf.write_text('version: 1.0\nclusters: {}\n')
    client = TestClient(create_app(config=str(conf)))
    client.conf = conf
    return client


def test_clusters_page_round_trip(api, keychain):
    assert api.get('/api/v1/clusters').json() == []
    r = api.post('/api/v1/clusters', json={'name': 'lab', 'api_host': 'slurm.test',
                                           'auth': 'token'})
    assert r.status_code == 201 and r.json()['auth'] == 'token'
    assert api.post('/api/v1/clusters', json={'name': 'lab', 'api_host': 'x'}).status_code == 409
    assert api.post('/api/v1/clusters', json={'api_host': 'x'}).status_code == 422
    assert api.put('/api/v1/clusters/lab', json={'api_host': 'x', 'auth': 'nope'}).status_code == 422

    test = api.post('/api/v1/clusters/lab/test').json()
    assert not test['ok'] and test['steps'][0]['step'] == 'Sign-in'
    assert api.put('/api/v1/clusters/lab/token', json={'token': 'nope'}).status_code == 422
    assert api.put('/api/v1/clusters/lab/token',
                   json={'token': jwt(sun='alice')}).status_code == 200
    assert api.post('/api/v1/clusters/lab/test').json()['ok']
    lab = api.get('/api/v1/clusters').json()[0]
    assert lab['name'] == 'lab' and lab['credential']['stored']

    assert api.delete('/api/v1/clusters/lab/token').status_code == 204
    assert api.delete('/api/v1/clusters/lab').status_code == 204
    assert api.delete('/api/v1/clusters/lab').status_code == 404
    assert api.post('/api/v1/clusters/nope/test').status_code == 404


def test_test_before_saving(api):
    r = api.post('/api/v1/clusters/test', json={'name': 'new', 'api_host': 'slurm.test'})
    assert r.json()['ok'] and api.get('/api/v1/clusters').json() == []
    assert api.post('/api/v1/clusters/test',
                    json={'api_host': 'h', 'auth': 'bad'}).status_code == 422


def test_team_server_clusters_are_for_admins(tmp_path, fake_cluster):
    from catena.identity import Authenticator

    class Header(Authenticator):
        multi_user = True

        def authenticate(self, request):
            name = request.headers.get('x-user')
            return Principal(name, roles=frozenset({'admin'}) if name == 'root' else frozenset())

    conf = tmp_path / 'server.yml'
    conf.write_text("version: 1.0\nclusters:\n  hpc:\n    api_host: slurm.test\n"
                    "    identity: per_user\n")
    api = TestClient(create_app(authenticator=Header(), config=str(conf)))
    body = {'name': 'lab', 'api_host': 'slurm.test'}
    assert api.post('/api/v1/clusters', json=body, headers={'x-user': 'bob'}).status_code == 403
    assert api.post('/api/v1/clusters', json=body, headers={'x-user': 'root'}).status_code == 201
    r = api.put('/api/v1/clusters/hpc/token', json={'token': jwt()}, headers={'x-user': 'bob'})
    assert r.status_code == 409 and '/me/credentials/hpc' in r.text


def test_sidecar_ready_line(tmp_path, monkeypatch, capsys):
    import uvicorn
    from catena.__main__ import main
    monkeypatch.setenv('CATENA_HOME', str(tmp_path))

    def fake_run(self):
        self.started = True
        time.sleep(0.3)
    monkeypatch.setattr(uvicorn.Server, 'run', fake_run)
    assert main(['serve', '--port', '0', '--ready-json', '--token', 't', '--no-plugins']) == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) == 1
    ready = json.loads(lines[0])
    assert ready['event'] == 'ready' and ready['token'] == 't'
    assert ready['url'].startswith('http://127.0.0.1:') and not ready['url'].endswith(':0')


def test_listed_profiles_carry_every_setting(tmp_path, keychain):
    """0.7.2: GET /clusters returns what PUT needs, so an editor doesn't drop settings."""
    conf = tmp_path / 'conf.yml'
    fields = {'api_host': 'slurm.lab', 'auth': 'token', 'user': 'alice',
              'ssh_files': 'alice@login.lab', 'log_dir': '/scratch/alice/logs'}
    save_cluster('lab', fields, conf, create=True)
    listed = next(c for c in list_clusters(conf) if c['name'] == 'lab')
    assert {k: listed[k] for k in fields} == fields
    keep = {k: v for k, v in listed.items() if k not in ('name', 'remote', 'credential')}
    save_cluster('lab', keep, conf)                       # saved back whole: nothing lost
    assert yaml.safe_load(conf.read_text())['clusters']['lab']['user'] == 'alice'
