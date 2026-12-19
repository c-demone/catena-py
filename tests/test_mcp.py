# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""catena mcp: read-only tools over catena's HTTP API."""
import asyncio

import pytest

pytest.importorskip('mcp')

from catena import mcp as cmcp

from conftest import write_manifest
from test_operations import THREE, three_scripts
from test_serve import api  # noqa: F401 (fixture)


class ClientApi(cmcp.HttpApi):
    """The tools against a TestClient, as a user (headers) of a team server."""
    timeout = None

    def __init__(self, client, headers=None):
        self.url = '/api/v1'
        self.session = client
        if headers:
            client.headers.update(headers)


@pytest.fixture
def failed_run(api, fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    assert api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'm1'}).status_code == 201
    return path


def test_tools_find_why_a_run_failed(api, failed_run):
    tools = cmcp.Tools(ClientApi(api))
    runs = tools.list_runs()
    assert [r['run_id'] for r in runs] == ['m1'] and runs[0]['status'] == 'FAILED'
    assert tools.list_runs(status='completed') == []
    assert tools.list_runs(cluster='elsewhere') == []
    run = tools.get_run('latest')
    assert run['first_failed'] == 'stats'
    assert {j['job']: j['state'] for j in run['jobs']}['stats'] == 'FAILED'
    assert {'from': 'clean', 'to': 'stats', 'kind': 'afterok'} in run['depends']
    assert tools.job_events('m1', 'stats')
    assert tools.job_details('m1', 'stats')['name'] == 'stats'


def test_logs_are_cut_to_the_tail(api, failed_run, monkeypatch):
    tools = cmcp.Tools(ClientApi(api))
    monkeypatch.setattr(cmcp.HttpApi, 'get',
                        lambda self, path, **p: '\n'.join(f'line {i}' for i in range(1000)))
    r = tools.job_logs('m1', 'stats', tail_lines=5)
    assert r['lines'] == 5 and r['text'].splitlines()[0] == 'line 995'


def test_manifests_are_checked_without_running(api, failed_run):
    tools = cmcp.Tools(ClientApi(api))
    plan = tools.plan_manifest(path=str(failed_run))
    assert plan and len(api.get('/api/v1/runs').json()) == 1          # nothing submitted
    assert tools.validate_manifest(yaml='jobs: nope\n')
    with pytest.raises(cmcp.ApiError):
        tools.validate_manifest()


def test_errors_come_back_to_the_assistant(api, fake_cluster):
    tool = cmcp._wrap(cmcp.Tools(ClientApi(api)).get_run)
    assert '404' in tool('no-such-run')['error']


def test_the_server_lists_read_only_tools(api, fake_cluster):
    server = cmcp.build_server(ClientApi(api))
    listed = asyncio.run(server.list_tools())
    assert sorted(t.name for t in listed) == sorted(cmcp.TOOL_NAMES)
    assert all(t.annotations.read_only_hint and t.annotations.destructive_hint is False
               for t in listed)
    assert all(t.description for t in listed)


def test_a_user_sees_only_their_runs(team, stored, tmp_path):
    from test_multiuser import as_
    from test_pipeline import PIPELINE, scripts
    scripts(tmp_path)
    path = tmp_path / 'p.yml'
    path.write_text(f"version: 1.0\ncluster_profile: hpc\n{PIPELINE}")
    team.put('/api/v1/me/clusters/hpc', json={'work_dir': str(tmp_path / 'home' / 'bob')},
             **as_('bob'))
    assert team.post('/api/v1/runs', json={'path': str(path), 'run_id': 'b1'},
                     **as_('bob')).status_code == 201
    alice = cmcp.Tools(ClientApi(team, {'x-user': 'alice'}))
    assert alice.list_runs() == []
    with pytest.raises(cmcp.ApiError, match='40[34]'):
        alice.get_run('b1')


def test_local_connects_in_process(fake_cluster):
    assert isinstance(cmcp.connect(), cmcp.LocalApi)
    assert cmcp.Tools(cmcp.connect()).list_runs() == []


from test_cluster_store import stored, team  # noqa: E402,F401 (fixtures)
from test_multiuser import vault  # noqa: E402,F401 (fixture)
