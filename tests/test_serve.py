# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.5.0: catena serve (HTTP API), graph conversion, code-server sessions."""
import json
import tempfile
from pathlib import Path

import pytest
import yaml

fastapi = pytest.importorskip('fastapi')
from fastapi.testclient import TestClient

from catena.graph import graph_to_manifest, graph_to_yaml, manifest_to_graph, yaml_to_graph
from catena.models import JobManifest
from catena.server.app import create_app, remove_discovery, write_discovery

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts

EXAMPLE = Path(__file__).parents[1] / 'dev' / 'slurm' / 'example' / 'pipeline.yml'


@pytest.fixture
def api(fake_cluster):
    return TestClient(create_app(token=None, poll=0.5))


def submitted(api, fake_cluster, tmp_path, run_id='s1'):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    r = api.post('/api/v1/runs', json={'path': str(path), 'run_id': run_id})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- graph ----------

def test_graph_round_trip_of_the_example():
    manifest = yaml.safe_load(EXAMPLE.read_text())
    graph = manifest_to_graph(manifest)
    assert [n['id'] for n in graph['nodes']] == ['clean', 'stats', 'report', 'sweep']
    data = {(e['source'], e.get('sourceHandle'), e['target'], e.get('targetHandle'))
            for e in graph['edges'] if e['kind'] == 'data'}
    assert ('clean', 'rates', 'report', 'rates') in data and ('stats', 'summary', 'report', 'summary') in data
    again = yaml.safe_load(graph_to_yaml(graph))
    a = JobManifest(**manifest).expand_jobs()
    b = JobManifest(**again).expand_jobs()
    assert [x.model_dump() for x in a] == [x.model_dump() for x in b]


def test_graph_dependencies_positions_and_errors():
    g = {'manifest': {'cluster_profile': 'dev'},
         'nodes': [{'id': 'a', 'data': {'command': 'true'}, 'position': {'x': 1, 'y': 2}},
                   {'id': 'b', 'data': {'command': 'true'}}],
         'edges': [{'source': 'a', 'target': 'b', 'kind': 'afterany'}]}
    m = graph_to_manifest(g)
    assert m['jobs'][1] == {'b': {'command': 'true', 'dependencies': {'afterany': 'a'}}}
    assert m['ui'] == {'positions': {'a': {'x': 1, 'y': 2}}}
    assert yaml_to_graph(yaml.safe_dump(m))['nodes'][0]['position'] == {'x': 1, 'y': 2}
    with pytest.raises(ValueError, match="unknown job 'c'"):
        graph_to_manifest({**g, 'edges': [{'source': 'c', 'target': 'b'}]})
    with pytest.raises(ValueError, match='sourceHandle'):
        graph_to_manifest({**g, 'edges': [{'source': 'a', 'target': 'b', 'kind': 'data'}]})


# ---------- API ----------

def test_auth(fake_cluster):
    secured = TestClient(create_app(token='s3cret'))
    assert secured.get('/api/v1/health').status_code == 200          # open
    assert secured.get('/api/v1/runs').status_code == 401
    assert secured.get('/api/v1/runs', headers={'Authorization': 'Bearer s3cret'}).status_code == 200
    assert secured.get('/api/v1/runs?token=s3cret').status_code == 200   # EventSource style


def test_openapi_schema(api):
    spec = api.get('/api/v1/openapi.json').json()
    for path in ('/api/v1/runs', '/api/v1/runs/{run_id}/stream', '/api/v1/manifests/plan',
                 '/api/v1/sessions', '/api/v1/runs/{run_id}/outputs/{job}/{output}/preview'):
        assert path in spec['paths']


def test_clusters(api, fake_cluster):
    names = [c['name'] for c in api.get(f'/api/v1/clusters?config={fake_cluster.config}').json()]
    assert 'test' in names


def test_manifest_endpoints(api, fake_cluster, tmp_path, monkeypatch):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    assert api.post('/api/v1/manifests/validate', json={'path': str(path)}).json() == \
        {'ok': True, 'jobs': 2, 'dependencies': 1}
    bad = api.post('/api/v1/manifests/validate',
                   json={'yaml': path.read_text().replace('clean.rates', 'nope.rates'),
                         'base_dir': str(tmp_path)}).json()
    assert bad['ok'] is False and 'nope' in bad['error']
    assert not list(tmp_path.glob('.catena-api-*'))                  # temp file removed
    plan = api.post('/api/v1/manifests/plan', json={'path': str(path)}).json()
    assert plan['order'] == ['clean', 'report'] and len(plan['graph']['nodes']) == 2
    # text is checked from a private temp folder, its paths still resolve in base_dir,
    # and nothing is written into base_dir (an app's project folder)
    before = sorted(x.name for x in tmp_path.iterdir())
    seen = []
    real = tempfile.mkdtemp
    def spy(*a, **k):
        d = real(*a, **k)
        seen.append(d)
        return d
    monkeypatch.setattr(tempfile, 'mkdtemp', spy)
    good = api.post('/api/v1/manifests/validate',
                    json={'yaml': path.read_text(), 'base_dir': str(tmp_path)}).json()
    assert good == {'ok': True, 'jobs': 2, 'dependencies': 1}
    assert sorted(x.name for x in tmp_path.iterdir()) == before
    assert seen and all(not Path(d).exists() for d in seen)          # temp folder removed
    graph = api.post('/api/v1/manifests/to-graph', json={'path': str(path)}).json()
    text = api.post('/api/v1/manifests/to-yaml', json={'graph': graph}).text
    assert 'clean.rates' in text


def test_run_lifecycle(api, fake_cluster, tmp_path):
    run = submitted(api, fake_cluster, tmp_path)
    assert run['run_id'] == 's1' and run['status'] == 'RUNNING'
    detail = api.get('/api/v1/runs/s1').json()
    assert detail['run']['status'] == 'COMPLETED' and detail['run']['counts'] == {'COMPLETED': 2}
    nodes = {n['id']: n['data']['state'] for n in detail['dag']['nodes']}
    assert nodes == {'clean': 'COMPLETED', 'report': 'COMPLETED'}
    assert any(e['kind'] == 'data' for e in detail['dag']['edges'])
    assert len(detail['timeline']) == 2
    assert [r['run_id'] for r in api.get('/api/v1/runs').json()] == ['s1']
    job = api.get('/api/v1/runs/s1/jobs/clean').json()
    assert job['details']['exit_code'] == 0 and job['log_paths']['out'].endswith('clean-100.out')
    assert api.get('/api/v1/runs/s1/jobs/nope').status_code == 404
    events = api.get('/api/v1/runs/s1/events?job=clean').json()
    assert 'output_sealed' in {e['kind'] for e in events}
    later = api.get(f"/api/v1/runs/s1/events?after={events[-1]['id']}").json()
    assert all(e['id'] > events[-1]['id'] for e in later)
    assert api.get('/api/v1/runs/s1/jobs/report/logs').status_code == 200
    assert api.get('/api/v1/runs/nope').status_code == 404


def test_outputs_and_preview(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 's2')
    api.get('/api/v1/runs/s2')
    outs = api.get('/api/v1/runs/s2/outputs').json()
    rates = [o for o in outs if o['output'] == 'rates'][0]
    assert rates['sealed'] and rates['manifest']['kind'] == 'table' and rates['manifest']['rows'] == 10
    pytest.importorskip('pyarrow')
    p = api.get('/api/v1/runs/s2/outputs/clean/rates/preview?rows=3').json()
    assert len(p['rows']) == 3 and p['total_rows'] == 10 and p['schema'][0]['name']


def test_stream_until_end(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 's3')
    with api.stream('GET', '/api/v1/runs/s3/stream?interval=0.5') as r:
        body = ''.join(r.iter_text())
    events = [line.split(': ', 1)[1] for line in body.splitlines() if line.startswith('event: ')]
    assert events[0] == 'state' and events[-1] == 'end' and 'run' in events and 'event' in events
    assert '"status": "COMPLETED"' in body


def test_cancel_running_jobs(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 's4')
    for rec in fake_cluster.jobs.values():          # pretend they're still queued
        rec['state'] = 'PENDING'
    assert api.post('/api/v1/runs/s4/cancel').json() == {'cancelled': ['clean', 'report']}
    run = api.get('/api/v1/runs/s4?refresh=false').json()['run']
    assert run['status'] == 'CANCELLED' and run['counts'] == {'CANCELLED': 2}


def test_discovery_file_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv('CATENA_HOME', str(tmp_path))
    path = write_discovery('127.0.0.1', 8765, 'tok')
    assert json.loads(path.read_text()) == {'url': 'http://127.0.0.1:8765', 'token': 'tok',
                                            'version': json.loads(path.read_text())['version']}
    assert oct(path.stat().st_mode & 0o777) == '0o600'


def test_discovery_file_removed_on_stop(tmp_path, monkeypatch):
    monkeypatch.setenv('CATENA_HOME', str(tmp_path))
    path = write_discovery('127.0.0.1', 8765, 'old')
    write_discovery('127.0.0.1', 8766, 'new')     # a second server started since
    assert not remove_discovery('old') and path.exists()
    assert remove_discovery('new') and not path.exists()
    assert not remove_discovery('new')            # already gone: no error


def test_serve_command_removes_discovery_file(tmp_path, monkeypatch):
    import uvicorn
    from catena.__main__ import main
    monkeypatch.setenv('CATENA_HOME', str(tmp_path))
    seen = {}
    monkeypatch.setattr(uvicorn.Server, 'run', lambda self: seen.update(
        during=(tmp_path / 'serve.json').exists()))
    assert main(['serve', '--token', 't']) == 0
    assert seen == {'during': True} and not (tmp_path / 'serve.json').exists()


# ---------- code-server sessions ----------

def test_session_start_get_stop(api, fake_cluster, keychain):
    r = api.post('/api/v1/sessions', json={'cluster': f'test@{fake_cluster.config}',
                                           'folder': '/data/project', 'hours': 1})
    assert r.status_code == 201, r.text
    s = r.json()
    assert s['password'] and s['port'] == 20000 + int(s['job_id']) % 20000
    body = fake_cluster.requests[-1]
    assert 'code-server --bind-addr' in body['script'] and '/data/project' in body['script']
    env = dict(e.split('=', 1) for e in body['job']['environment'])
    assert env['CATENA_SESSION_PASSWORD'] == s['password']
    assert body['job']['time_limit']['number'] == 60
    assert api.get(f"/api/v1/sessions/{s['id']}").json()['id'] == s['id']
    assert [x['id'] for x in api.get('/api/v1/sessions').json()] == [s['id']]
    assert api.delete(f"/api/v1/sessions/{s['id']}").json()['state'] == 'CANCELLED'
    assert api.get('/api/v1/sessions/nope').status_code == 404



def test_metrics_and_nodes_endpoints(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 's9')
    api.get('/api/v1/runs/s9')
    m = api.get('/api/v1/runs/s9/jobs/clean/metrics').json()
    assert 'allocation' in m and isinstance(m['samples'], list)
    nodes = api.get(f'/api/v1/clusters/test/nodes?config={fake_cluster.config}').json()
    assert nodes[0]['name'] == 'fake-node' and nodes[0]['cpu_percent'] == 75


def test_runs_list_refreshes_running_runs(api, fake_cluster, tmp_path):
    """0.7.2: a finished run doesn't stay RUNNING in GET /runs."""
    submitted(api, fake_cluster, tmp_path, run_id='live')
    stale = api.get('/api/v1/runs?refresh=false').json()
    assert stale[0]['status'] == 'RUNNING' and stale[0]['remote'] is False
    fresh = api.get('/api/v1/runs').json()[0]
    assert fresh['status'] == 'COMPLETED'
    assert (fresh['job_count'], fresh['completed']) == (2, 2)


def test_run_with_a_partition_override(api, fake_cluster, tmp_path):
    """`partition` applies to jobs that don't name their own; theirs wins."""
    scripts(tmp_path)
    body = PIPELINE.replace("job_script: clean.py", "job_script: clean.py\n      partition: big", 1)
    assert "partition: big" in body
    path = write_manifest(tmp_path, fake_cluster.config, body)
    r = api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'p1', 'partition': 'gpu'})
    assert r.status_code == 201, r.text
    parts = {b['job']['name']: b['job'].get('partition') for b in fake_cluster.requests}
    assert parts == {'clean': 'big', 'report': 'gpu'}


def test_preview_of_a_remote_run_copies_a_sample(api, fake_cluster, tmp_path, monkeypatch):
    pytest.importorskip('pyarrow')
    import shutil
    from catena.lib import files
    from catena.store import open_store
    submitted(api, fake_cluster, tmp_path, 's9')
    api.get('/api/v1/runs/s9')
    store = open_store()
    rec = store.get_run('s9')
    store.add_run({**rec, 'remote': True})
    fetched = []

    class OverSsh(files.LocalFiles):              # the cluster's files, as ssh would see them
        def fetch(self, path, dest, max_bytes):
            fetched.append(path)
            shutil.copy(path, dest)
            return len(open(path, 'rb').read())

    monkeypatch.setattr(files, 'files_for', lambda *a, **k: OverSsh())
    p = api.get('/api/v1/runs/s9/outputs/clean/rates/preview?rows=3').json()
    assert len(p['rows']) == 3 and p['total_rows'] == 10 and p['sampled_files'] == 1
    assert len(fetched) == 1 and fetched[0].endswith('.parquet')

    monkeypatch.setenv('CATENA_SAMPLE_MAX_MB', '0')

    class TooBig(OverSsh):
        def fetch(self, path, dest, max_bytes):
            raise files.FileAccessError(f'{path} is 9 MB, over the 0 MB fetch limit')

    monkeypatch.setattr(files, 'files_for', lambda *a, **k: TooBig())
    r = api.get('/api/v1/runs/s9/outputs/clean/rates/preview?rows=3')
    assert r.status_code == 409 and 'fetch limit' in r.text
