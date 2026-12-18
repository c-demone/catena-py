# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Cluster profiles in the run store (CATENA_CLUSTERS=store): import, admin edits,
each user's own values, and runs that use them."""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from catena import clusters
from catena.identity import acting_as
from catena.lib.slurmrest import load_profile
from catena.server.app import POLICY, create_app
from catena.store import open_store

from test_multiuser import ALICE, BOB, HeaderAuth, as_, vault  # noqa: F401 (fixture)
from test_pipeline import PIPELINE, scripts

HPC = ("  hpc:\n    backend: slurm\n    api_host: slurm.test\n    api_version: '0.0.40'\n"
       "    identity: impersonate\n    work_dir: /home/{user}/catena\n")


@pytest.fixture
def stored(fake_cluster, monkeypatch):
    """conf.yml in CATENA_HOME (imported on first use), profiles kept in the store."""
    home = Path(os.environ['CATENA_HOME'])
    (home / 'conf.yml').write_text(fake_cluster.config.read_text() + HPC)
    monkeypatch.setenv('CATENA_CLUSTERS', 'store')
    return fake_cluster


@pytest.fixture
def team(stored, tmp_path, vault):
    for user in ('alice_u', 'bob'):
        (tmp_path / 'home' / user).mkdir(parents=True)

    def plugin(app):
        app.state.authenticator = HeaderAuth()
        POLICY['workspaces'] = str(tmp_path)

    return TestClient(create_app(plugins=[('test-sso', plugin)], poll=0.5))


def test_conf_yml_is_imported_once(stored):
    assert [c['name'] for c in clusters.list_clusters()] == ['hpc', 'test']
    assert load_profile('hpc').api_host == 'slurm.test'
    clusters.delete_cluster('hpc')
    # deleting sticks: conf.yml isn't read again
    assert [c['name'] for c in clusters.list_clusters()] == ['test']
    assert 'hpc' not in (Path(os.environ['CATENA_HOME']) / 'conf.yml').read_text().split('clusters')[0]


def test_saving_goes_to_the_store_not_the_file(stored):
    conf = Path(os.environ['CATENA_HOME']) / 'conf.yml'
    before = conf.read_text()
    clusters.save_cluster('gpu', {'api_host': 'gpu.test'}, create=True)
    assert conf.read_text() == before
    assert open_store().cluster_rows()['gpu'] == {'backend': 'slurm', 'api_host': 'gpu.test'}
    with pytest.raises(clusters.ClusterError, match='already'):
        clusters.save_cluster('gpu', {'api_host': 'x'}, create=True)


def test_a_users_own_values_apply_to_them_only(stored):
    with acting_as(ALICE):
        clusters.set_my_settings('hpc', {'work_dir': '/scratch/alice'})
        assert load_profile('hpc').work_dir == '/scratch/alice'
        assert clusters.my_settings('hpc') == {'work_dir': '/scratch/alice'}
    with acting_as(BOB):
        assert load_profile('hpc').work_dir == '/home/{user}/catena'
    with acting_as(ALICE):
        with pytest.raises(clusters.ClusterError, match='not api_host'):
            clusters.set_my_settings('hpc', {'api_host': 'evil.test'})
        clusters.set_my_settings('hpc', {})                   # back to the profile's
        assert load_profile('hpc').work_dir == '/home/{user}/catena'


def test_own_values_need_a_team_server(fake_cluster):
    with acting_as(ALICE), pytest.raises(clusters.ClusterError, match='team server'):
        clusters.set_my_settings('test', {'work_dir': '/x'})


def test_api_admins_edit_users_set_their_own(team, stored, tmp_path):
    assert team.post('/api/v1/clusters', json={'name': 'gpu', 'api_host': 'gpu.test'},
                     **as_('alice')).status_code == 403
    r = team.post('/api/v1/clusters', json={'name': 'gpu', 'api_host': 'gpu.test'}, **as_('admin'))
    assert r.status_code == 201, r.text

    mine = f'{tmp_path}/home/alice_u'
    r = team.put('/api/v1/me/clusters/hpc', json={'work_dir': mine}, **as_('alice'))
    assert r.status_code == 200 and r.json() == {'work_dir': mine}, r.text
    assert team.put('/api/v1/me/clusters/nope', json={}, **as_('alice')).status_code == 404

    listed = {c['name']: c for c in team.get('/api/v1/clusters', **as_('alice')).json()}
    assert set(listed) == {'gpu', 'hpc', 'test'}
    assert listed['hpc']['work_dir'] == mine and listed['hpc']['mine'] == {'work_dir': mine}
    other = {c['name']: c for c in team.get('/api/v1/clusters', **as_('bob')).json()}
    assert other['hpc']['work_dir'] == '/home/{user}/catena' and other['hpc']['mine'] == {}

    # alice's run starts in her own work_dir
    scripts(tmp_path)
    path = tmp_path / 'p.yml'
    path.write_text(f"version: 1.0\ncluster_profile: hpc\n{PIPELINE}")
    r = team.post('/api/v1/runs', json={'path': str(path), 'run_id': 'a1'}, **as_('alice'))
    assert r.status_code == 201, r.text
    assert {b['job']['current_working_directory'] for b in stored.requests} == {mine}


def test_a_config_file_and_the_store_dont_mix(stored):
    with pytest.raises(ValueError, match='leave out the config file'):
        create_app(config=str(stored.config))
