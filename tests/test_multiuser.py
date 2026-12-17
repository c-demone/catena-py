# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.6.0: the plug-in points for a multi-user server (catena.identity), Slurm
identity modes, run owners, the store's schema upgrade and pluggable backend."""
import sqlite3

import pytest

from catena import identity
from catena.identity import Authenticator, AuthenticationError, CredentialVault, Principal
from catena.lib import credentials
from catena.lib.credentials import CredentialError, provider_for
from catena.store import RunStore, open_store

fastapi = pytest.importorskip('fastapi')
from fastapi.testclient import TestClient            # noqa: E402

from catena.server.app import create_app             # noqa: E402
from conftest import write_manifest                  # noqa: E402
from test_pipeline import PIPELINE, scripts          # noqa: E402

ALICE = Principal('alice', slurm_user='alice_u')


def jwt(user='x', exp=4102444800):
    import base64
    import json
    body = base64.urlsafe_b64encode(json.dumps({'sun': user, 'exp': exp}).encode()).decode().rstrip('=')
    return f'e30.{body}.sig'
BOB = Principal('bob')
ADMIN = Principal('root-admin', roles=frozenset({'admin'}))


class Profile:
    def __init__(self, identity='shared', auth='scontrol', verify_user='auto'):
        self.identity, self.auth, self.user, self.token_lifespan = identity, auth, None, 7200
        self.api_host, self.api_version, self.verify_user = 'slurm.test', '0.0.40', verify_user


class DictVault(CredentialVault):
    def __init__(self):
        self.tokens = {}

    def get_token(self, principal, cluster):
        return self.tokens.get((principal.name, cluster))

    def set_token(self, principal, cluster, token):
        self.tokens[(principal.name, cluster)] = token

    def delete_token(self, principal, cluster):
        return self.tokens.pop((principal.name, cluster), None) is not None


@pytest.fixture
def vault():
    v = DictVault()
    identity.set_vault(v)
    yield v
    identity.set_vault(None)


# ---------- Slurm identity per profile ----------

def test_shared_profile_ignores_the_principal(fake_cluster):
    with identity.acting_as(ALICE):
        cred = provider_for('test', Profile('shared')).credential()
    assert cred.token == 'test-token' and cred.user != 'alice_u'


def test_impersonate_sends_the_users_slurm_name(fake_cluster):
    with identity.acting_as(ALICE):
        p = provider_for('test', Profile('impersonate'))
        h = p.headers()
    assert h['X-SLURM-USER-NAME'] == 'alice_u' and h['X-SLURM-USER-TOKEN'] == 'test-token'
    assert 'as alice_u' in p.describe()
    # without a principal (the CLI) the profile works as before
    assert provider_for('test', Profile('impersonate')).credential().user != 'alice_u'


def test_impersonation_checks_the_slurm_account(fake_cluster):
    fake_cluster.slurm_users = {'alice_u'}
    with identity.acting_as(ALICE):
        assert provider_for('test', Profile('impersonate')).headers()['X-SLURM-USER-NAME'] == 'alice_u'
    with identity.acting_as(BOB), pytest.raises(CredentialError, match="no Slurm account 'bob'"):
        provider_for('test', Profile('impersonate')).headers()
    with identity.acting_as(BOB):                         # verify_user: never skips it
        assert provider_for('test', Profile('impersonate', verify_user='never')).headers()


def test_user_check_without_accounting(fake_cluster):
    fake_cluster.accounting = False                       # the cluster can't tell
    with identity.acting_as(BOB):
        assert provider_for('test', Profile('impersonate')).headers()     # auto: go ahead
        credentials.reset()
        with pytest.raises(CredentialError, match="verify_user is 'always'"):
            provider_for('test', Profile('impersonate', verify_user='always')).headers()


def test_user_check_answers_are_kept(fake_cluster):
    fake_cluster.slurm_users = {'alice_u'}
    calls = []
    real_get = fake_cluster.get

    def counting(url, **kw):
        calls.append(url)
        return real_get(url, **kw)
    import requests
    requests.get, saved = counting, requests.get
    try:
        with identity.acting_as(ALICE):
            for _ in range(3):
                provider_for('test', Profile('impersonate')).headers()
    finally:
        requests.get = saved
    assert len([u for u in calls if '/user/alice_u' in u]) == 1


def test_per_user_takes_the_users_own_token(fake_cluster, vault):
    with identity.acting_as(ALICE):
        with pytest.raises(CredentialError, match='no Slurm token stored for alice'):
            provider_for('hpc', Profile('per_user')).credential()
        vault.set_token(ALICE, 'hpc', jwt('alice'))
        cred = provider_for('hpc', Profile('per_user')).credential()
    assert (cred.user, cred.token, cred.source) == ('alice_u', jwt('alice'), 'vault')


def test_per_user_without_a_vault_says_so(fake_cluster):
    with identity.acting_as(ALICE), pytest.raises(CredentialError, match='no credential vault'):
        provider_for('hpc', Profile('per_user')).credential()


def test_identity_is_validated(tmp_path):
    from catena.models.config import SlurmCluster
    assert SlurmCluster(api_host='h', identity='impersonate').identity == 'impersonate'
    with pytest.raises(ValueError, match='identity must be one of'):
        SlurmCluster(api_host='h', identity='everyone')


def test_user_placeholder_in_profile_paths():
    with identity.acting_as(ALICE):
        assert identity.expand_user('/home/{user}/catena') == '/home/alice_u/catena'
    assert identity.expand_user('/scratch/x') == '/scratch/x'
    assert '{user}' not in identity.expand_user('/home/{user}')


# ---------- the store ----------

def test_store_upgrades_a_v1_database(tmp_path):
    path = tmp_path / 'old.db'
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE runs (run_id TEXT PRIMARY KEY, manifest TEXT, profile TEXT,
            cluster_profile TEXT, lux_root TEXT, remote INTEGER DEFAULT 0, work_dir TEXT,
            log_dir TEXT, submitted REAL, finished REAL, status TEXT DEFAULT 'RUNNING');
        CREATE TABLE sessions (id TEXT PRIMARY KEY, cluster TEXT, job_id TEXT, port INTEGER,
            folder TEXT, created REAL, state TEXT);
        INSERT INTO meta VALUES ('schema', '1');
        INSERT INTO runs (run_id, submitted) VALUES ('old', 1);""")
    db.commit()
    db.close()
    store = RunStore(path)
    assert 'owner' in store._columns('runs') and 'owner' in store._columns('sessions')
    assert store.get_run('old')['owner'] is None
    assert 'parent_run' in store._columns('runs') and 'reused_from' in store._columns('jobs')
    assert 'notify' in store._columns('runs')
    assert {'array', 'tasks'} <= set(store._columns('jobs'))
    assert store._q("SELECT value FROM meta WHERE key='schema'").fetchone()['value'] == '4'
    RunStore(path)                                    # opening again changes nothing


def test_runs_belong_to_whoever_submitted_them(tmp_path):
    store = RunStore(tmp_path / 'c.db')
    store.add_run({'run_id': 'mine', 'submitted': 2})
    with identity.acting_as(ALICE):
        store.add_run({'run_id': 'a1', 'submitted': 3})
    with identity.acting_as(BOB):
        store.add_run({'run_id': 'b1', 'submitted': 4})
    assert [r['run_id'] for r in store.list_runs()] == ['b1', 'a1', 'mine']
    assert [r['run_id'] for r in store.list_runs(owner='alice')] == ['a1']
    assert store.find_run('latest', owner='alice') == 'a1'
    assert store.find_run('b', owner='alice') is None and store.find_run('b') == 'b1'
    # submitting again keeps the run's row (upsert) and its owner
    store.add_run({'run_id': 'a1', 'submitted': 5, 'owner': 'alice'})
    assert store.get_run('a1')['owner'] == 'alice' and len(store.list_runs()) == 3


def test_store_url_and_plugins(tmp_path, monkeypatch):
    store = open_store(f'sqlite:///{tmp_path}/via-url.db')
    assert store.path == tmp_path / 'via-url.db'
    monkeypatch.setenv('CATENA_STORE', str(tmp_path / 'env.db'))
    assert open_store().path == tmp_path / 'env.db'
    import catena.store as store_module
    # as if no plug-in were installed
    monkeypatch.setattr(store_module, '_factory', lambda scheme: store_module.STORE_FACTORIES.get(scheme))
    monkeypatch.setattr(store_module, 'STORE_FACTORIES', {})
    with pytest.raises(RuntimeError, match='catena-enterprise for Postgres'):
        open_store('postgresql://db/catena')
    monkeypatch.setitem(store_module.STORE_FACTORIES, 'memdb',
                        lambda url: RunStore(tmp_path / 'plugin.db'))
    assert open_store('memdb://x').path == tmp_path / 'plugin.db'


# ---------- a multi-user server ----------

class HeaderAuth(Authenticator):
    """Test stand-in for SSO: the user name comes in a header."""
    multi_user = True
    users = {'alice': ALICE, 'bob': BOB, 'admin': ADMIN}

    def authenticate(self, request):
        user = self.users.get(request.headers.get('x-user', ''))
        if user is None:
            raise AuthenticationError('sign in first')
        return user

    def describe(self):
        return {'kind': 'test'}


@pytest.fixture
def multi(fake_cluster, tmp_path, vault):
    """A multi-user server whose `hpc` profile is remote, per user, impersonated."""
    for user in ('alice_u', 'bob'):
        (tmp_path / 'home' / user).mkdir(parents=True)
    with open(fake_cluster.config, 'a') as f:
        f.write(f"  hpc:\n    backend: slurm\n    api_host: slurm.test\n    api_version: '0.0.40'\n"
                f"    identity: impersonate\n    work_dir: {tmp_path}/home/{{user}}\n"
                f"  mine:\n    backend: slurm\n    api_host: slurm.test\n    identity: per_user\n")
    calls = []

    def plugin(app):
        from catena.server.app import POLICY
        app.state.authenticator = HeaderAuth()
        POLICY['workspaces'] = str(tmp_path)
        calls.append(app)

    client = TestClient(create_app(plugins=[('test-sso', plugin)], poll=0.5,
                                   config=str(fake_cluster.config)))
    client.calls = calls
    return client


def as_(user):
    return {'headers': {'x-user': user}}


def submit(multi, fake_cluster, tmp_path, user, run_id, cluster='hpc'):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE, name=f'{run_id}.yml')
    return multi.post('/api/v1/runs', json={'path': str(path), 'run_id': run_id,
                                            'cluster': cluster, 'lux_root': None}, **as_(user))


def test_plugin_sets_up_sign_in(multi):
    assert len(multi.calls) == 1
    assert multi.get('/api/v1/health').json()['plugins'] == ['test-sso']
    assert multi.get('/api/v1/auth').json() == {'kind': 'test', 'multi_user': True}
    assert multi.get('/api/v1/runs').status_code == 401
    me = multi.get('/api/v1/me', **as_('alice')).json()
    assert me['name'] == 'alice' and me['slurm_user'] == 'alice_u' and not me['single_user']


def test_each_user_sees_their_own_runs(multi, fake_cluster, tmp_path):
    r = submit(multi, fake_cluster, tmp_path, 'alice', 'run-a')
    assert r.status_code == 201, r.text
    assert submit(multi, fake_cluster, tmp_path, 'bob', 'run-b').status_code == 201
    # jobs went to slurmrestd as the signed-in user, from their own folder
    names = {h['X-SLURM-USER-NAME'] for h in fake_cluster.headers}
    assert names == {'alice_u', 'bob'}
    dirs = {b['job']['current_working_directory'] for b in fake_cluster.requests}
    assert dirs == {f'{tmp_path}/home/alice_u', f'{tmp_path}/home/bob'}

    assert [x['run_id'] for x in multi.get('/api/v1/runs', **as_('alice')).json()] == ['run-a']
    assert multi.get('/api/v1/runs/run-b', **as_('alice')).status_code == 404
    assert multi.get('/api/v1/runs/run-a?refresh=false', **as_('alice')).status_code == 200
    assert {x['run_id'] for x in multi.get('/api/v1/runs', **as_('admin')).json()} == {'run-a', 'run-b'}


def test_unknown_slurm_account_is_refused_at_submit(multi, fake_cluster, tmp_path):
    fake_cluster.slurm_users = {'alice_u'}
    r = submit(multi, fake_cluster, tmp_path, 'bob', 'run-b')
    assert r.status_code == 403 and "no Slurm account 'bob'" in r.text
    assert not fake_cluster.requests                      # nothing reached Slurm
    assert submit(multi, fake_cluster, tmp_path, 'alice', 'run-a').status_code == 201


def test_multi_user_server_guards_its_filesystem(multi, fake_cluster, tmp_path):
    # the shared (non-remote) profile would write on this server: refused
    assert submit(multi, fake_cluster, tmp_path, 'alice', 'x', cluster='test').status_code == 403
    r = multi.post('/api/v1/runs', json={'path': '/etc/passwd'}, **as_('alice'))
    assert r.status_code == 403 and 'workspace' in r.text
    r = multi.get('/api/v1/clusters?config=/etc/catena.yml', **as_('alice'))
    assert r.status_code == 403
    r = multi.post('/api/v1/runs', json={'yaml': 'jobs: []', 'cluster': 'hpc@/tmp/c.yml'},
                   **as_('alice'))
    assert r.status_code == 403


def test_my_credentials(multi, vault):
    assert multi.get('/api/v1/me/credentials', **as_('bob')).json() == \
        [{'cluster': 'mine', 'stored': False, 'expires': None}]
    assert multi.put('/api/v1/me/credentials/mine', json={'token': 'nope'},
                     **as_('bob')).status_code == 422
    r = multi.put('/api/v1/me/credentials/mine', json={'token': f' {jwt("bob")} '}, **as_('bob'))
    assert r.status_code == 204 and vault.tokens == {('bob', 'mine'): jwt('bob')}
    assert multi.get('/api/v1/me/credentials', **as_('bob')).json() == \
        [{'cluster': 'mine', 'stored': True, 'expires': 4102444800}]
    assert multi.put('/api/v1/me/credentials/hpc', json={'token': 't'},
                     **as_('bob')).status_code == 404
    assert multi.delete('/api/v1/me/credentials/mine', **as_('bob')).status_code == 204
    assert multi.delete('/api/v1/me/credentials/mine', **as_('bob')).status_code == 404


def test_single_user_server_is_unchanged(fake_cluster):
    api = TestClient(create_app(token='t'))
    assert api.get('/api/v1/me').status_code == 401
    me = api.get('/api/v1/me', headers={'Authorization': 'Bearer t'}).json()
    assert me['single_user'] and me['roles'] == ['admin']
    assert api.get('/api/v1/auth').json() == {'kind': 'token', 'multi_user': False}
    assert api.get('/api/v1/me/credentials',
                   headers={'Authorization': 'Bearer t'}).status_code == 409
