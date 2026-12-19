# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""The audit log: what's recorded, who can read it, JSON lines for a SIEM."""
import json

import pytest

from catena import audit
from catena.__main__ import main

from conftest import write_manifest
from test_cluster_store import stored, team  # noqa: F401 (fixtures)
from test_operations import THREE, three_scripts
from test_multiuser import as_, vault  # noqa: F401 (fixture)
from test_serve import api, submitted  # noqa: F401 (fixture)


def test_runs_are_recorded_with_who_and_where(api, fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    assert api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'a1'}).status_code == 201
    api.get('/api/v1/runs/a1')
    assert api.post('/api/v1/runs/a1/cancel').status_code == 200
    three_scripts(tmp_path)
    r = api.post('/api/v1/runs/a1/retry', json={'run_id': 'a2'})
    assert r.status_code == 201, r.text
    rows = api.get('/api/v1/audit').json()
    assert [(r['action'], r['target']) for r in rows] == [
        ('runs.retry', 'a2'), ('runs.cancel', 'a1'), ('runs.submit', 'a1')]
    assert rows[0]['detail'] == {'of': 'a1'}
    assert rows[2]['detail']['cluster'].startswith('test')
    assert all(r['outcome'] == 'ok' and r['source'] == 'testclient' and r['actor'] for r in rows)
    # filters: an area, and a time window
    assert len(api.get('/api/v1/audit?action=runs.cancel').json()) == 1
    assert len(api.get('/api/v1/audit?action=runs').json()) == 3
    assert api.get('/api/v1/audit?since=nonsense').status_code == 422


def test_jsonl_is_oldest_first(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 'a3')
    api.post('/api/v1/runs/a3/cancel')
    r = api.get('/api/v1/audit?format=jsonl')
    lines = [json.loads(line) for line in r.text.splitlines()]
    assert r.headers['content-type'].startswith('application/x-ndjson')
    assert [x['action'] for x in lines] == ['runs.submit', 'runs.cancel']


def test_audit_log_file_for_a_shipper(tmp_path, monkeypatch):
    out = tmp_path / 'audit.jsonl'
    monkeypatch.setenv('CATENA_AUDIT_LOG', str(out))
    audit.record('auth.sign_in', 'alice', actor='alice', method='oidc')
    entry = json.loads(out.read_text())
    assert entry['action'] == 'auth.sign_in' and entry['detail'] == {'method': 'oidc'}


def test_team_server_admin_changes_and_refusals(team, stored, tmp_path):
    assert team.post('/api/v1/clusters', json={'name': 'gpu', 'api_host': 'g.test'},
                     **as_('alice')).status_code == 403
    assert team.post('/api/v1/clusters', json={'name': 'gpu', 'api_host': 'g.test'},
                     **as_('admin')).status_code == 201
    assert team.delete('/api/v1/clusters/gpu', **as_('admin')).status_code == 204
    team.put('/api/v1/me/clusters/hpc', json={'work_dir': str(tmp_path / 'home' / 'alice_u')},
             **as_('alice'))
    # only admins read it
    assert team.get('/api/v1/audit', **as_('alice')).status_code == 403
    rows = team.get('/api/v1/audit', **as_('admin')).json()
    got = [(r['actor'], r['action'], r['target'], r['outcome']) for r in reversed(rows)]
    assert got == [('alice', 'clusters.add', 'gpu', 'denied'),
                   ('root-admin', 'clusters.add', 'gpu', 'ok'),
                   ('root-admin', 'clusters.delete', 'gpu', 'ok'),
                   ('alice', 'me.clusters.set', 'hpc', 'ok'),
                   ('alice', 'audit.read', None, 'denied')]
    # field names, never values (a profile can hold secrets)
    assert rows[-2]['detail'] == {'fields': ['api_host', 'backend']}
    assert 'g.test' not in json.dumps(rows)


def test_cli(api, fake_cluster, tmp_path, capsys):
    submitted(api, fake_cluster, tmp_path, 'a4')
    assert main(['audit']) == 0
    assert 'runs.submit' in capsys.readouterr().out
    assert main(['audit', '--json']) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[0])['target'] == 'a4'
    assert main(['audit', '--since', 'soon']) == 2


def test_since_forms():
    import time
    assert abs(audit.parse_since('2h') - (time.time() - 7200)) < 5
    assert audit.parse_since('1700000000') == 1700000000
    assert audit.parse_since('2026-12-01') > 1.7e9
    with pytest.raises(ValueError):
        audit.parse_since('yesterday')
