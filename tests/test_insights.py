# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Insights (catena.insights): history per job, recommendations, applying them at
submit, pausing after a failure, and the CLI and API around them."""
import json

import pytest

from catena import insights
from catena.models.job_manifest import OptimizeSpec
from catena.store import open_store

from conftest import write_manifest

PIPE = '/proj/catena.yml'


def add_run(store, run_id, ts, jobs, pipeline=PIPE, optimize=None, owner=None):
    """A finished run whose jobs asked for and used what `jobs` says:
    {name: {state, cpus, mem, time, peak, elapsed, cpu_s, queued, code, partition}}."""
    store.add_run({'run_id': run_id, 'manifest': pipeline, 'pipeline': pipeline,
                   'submitted': ts, 'optimize': optimize, 'owner': owner,
                   'jobs': [{'name': n, 'jobid': f'{run_id}{i}', 'code': j.get('code', 'c1'),
                             'requested': {'cpus': j.get('cpus', 4),
                                           'memory_mb': j.get('mem', 8192),
                                           'time_minutes': j.get('time', 120),
                                           'partition': j.get('partition', 'cpu'),
                                           'memory_field': 'memory_per_node',
                                           **({'tuned': j['tuned']} if 'tuned' in j else {})}}
                            for i, (n, j) in enumerate(jobs.items())]})
    for n, j in jobs.items():
        start = ts + j.get('queued', 30)
        store.set_details(run_id, n, {
            'job_id': run_id, 'state': j.get('state', 'COMPLETED'),
            'submit_time': ts, 'start_time': start, 'end_time': start + j.get('elapsed', 600),
            'usage': {'cpu_seconds': j.get('cpu_s', 600 * 3.6),
                      'peak_memory_mb': j.get('peak', 2000),
                      'elapsed_seconds': j.get('elapsed', 600)}})
        store.record_state(run_id, n, j.get('state', 'COMPLETED'))
    store.finish_run(run_id, 'COMPLETED', ts + 1000)


def five_runs(store, **job):
    for i in range(5):
        add_run(store, f'r{i}', 1_000_000 + i * 3600,
                {'train': {**job, 'peak': job.get('peak', 2000) + i * 10}})


# ---------- identity ----------

def test_pipeline_key_and_name():
    assert insights.pipeline_key('nightly', '/a/catena.yml') == 'nightly'
    assert insights.pipeline_key(None, '/a/catena.yml') == '/a/catena.yml'
    assert insights.pipeline_key(None, '/tmp/x/manifest.yml', '/home/al/proj', True) == \
        '/home/al/proj/manifest.yml'
    assert insights.display_name('/home/al/proj/catena.yml') == 'proj/catena.yml'
    assert insights.display_name('nightly') == 'nightly'


def test_job_code_changes_with_the_script(tmp_path):
    class Job:
        job_script = 'train.py'
        command = env_extra = job_script_args = container = env_modules = array = None
    (tmp_path / 'train.py').write_text('print(1)')
    a = insights.job_code(Job, tmp_path)
    Job.env_extra = {'LUX_RUN': 'x'}                       # Lux paths don't count
    assert insights.job_code(Job, tmp_path) == a
    (tmp_path / 'train.py').write_text('print(2)')
    assert insights.job_code(Job, tmp_path) != a


def test_requested_from_sbatch_options():
    r = insights.requested_from({'cpus_per_task': 4, 'memory_per_cpu': '2G',
                                 'time_limit': '01:30:00', 'partition': 'gpu'})
    assert r == {'cpus': 4, 'memory_mb': 8192, 'time_minutes': 90, 'partition': 'gpu',
                 'memory_field': 'memory_per_cpu'}


# ---------- history and recommendations ----------

def test_history_stops_where_the_code_or_input_size_changed():
    spec = OptimizeSpec()
    s = [{'code': 'b', 'input_bytes': 100}, {'code': 'b', 'input_bytes': 150},
         {'code': 'b', 'input_bytes': 900}, {'code': 'a', 'input_bytes': 100}]
    kept, left = insights.history(s, spec)
    assert len(kept) == 2 and left == {'code_changed': 0, 'input_size_changed': 2}
    kept, left = insights.history(s[:2] + s[3:], spec)
    assert len(kept) == 2 and left['code_changed'] == 1


def test_a_job_that_asks_for_too_much_gets_smaller_requests():
    store = open_store()
    five_runs(store, cpus=8, mem=16384, time=240, peak=2000, elapsed=600, cpu_s=600 * 1.5)
    report = insights.pipeline_insights(store, PIPE)
    job = report['jobs'][0]
    assert job['runs'] == 5 and job['endings'] == {'COMPLETED': 5}
    recs = {r['kind']: r for r in job['recommendations']}
    # p95 of 2000..2040 MB = 2038, plus 20% = 2446, rounded up to 256 MB
    assert recs['memory']['value'] == 2560 and recs['memory']['current'] == 16384
    # 600 s plus 30% = 13 min
    assert recs['time']['value'] == 13
    # 1.5 CPUs used of 8; enough that they'd be 90% busy
    assert recs['cpus']['value'] == 2
    assert all(recs[k]['auto'] for k in ('memory', 'time', 'cpus'))
    assert job['core_hours']['total'] == pytest.approx(5 * 8 * 600 / 3600, abs=0.001)


def test_no_recommendation_for_a_job_that_asks_for_about_what_it_uses():
    store = open_store()
    five_runs(store, cpus=2, mem=2560, time=13, peak=2000, elapsed=600, cpu_s=600 * 1.4)
    recs = insights.pipeline_insights(store, PIPE)['jobs'][0]['recommendations']
    assert [r['kind'] for r in recs] == ['reuse']        # same code each time, no inputs


def test_too_few_runs_recommend_nothing():
    store = open_store()
    add_run(store, 'r0', 1_000_000, {'train': {'mem': 64000}})
    assert insights.pipeline_insights(store, PIPE)['jobs'][0]['recommendations'] == []


def test_out_of_memory_and_timeout_ask_for_more():
    store = open_store()
    five_runs(store)
    add_run(store, 'r9', 2_000_000, {'train': {'state': 'OUT_OF_MEMORY', 'mem': 4096}})
    recs = {r['kind']: r for r in insights.pipeline_insights(store, PIPE)['jobs'][0]
            ['recommendations']}
    assert recs['memory']['value'] == 5120 and 'ran out of memory' in recs['memory']['reason']
    add_run(store, 'r10', 2_100_000, {'train': {'state': 'TIMEOUT', 'time': 30}})
    recs = {r['kind']: r for r in insights.pipeline_insights(store, PIPE)['jobs'][0]
            ['recommendations']}
    assert recs['time']['value'] == 60


def test_runs_that_ran_out_of_memory_count_with_their_request():
    # E10: leaving them out made a job that sometimes runs out look smaller than it is
    store = open_store()
    for i in range(10):
        oom = i % 3 == 0
        add_run(store, f'r{i}', 1_000_000 + i * 3600,
                {'train': {'mem': 2048, 'state': 'OUT_OF_MEMORY' if oom else 'COMPLETED',
                           'peak': 2048 if oom else 1950}})
    add_run(store, 'r99', 2_000_000, {'train': {'mem': 2048, 'peak': 1950}})
    recs = {r['kind']: r for r in insights.pipeline_insights(store, PIPE)['jobs'][0]
            ['recommendations']}
    assert recs['memory']['value'] == 2560                  # 2048 x 1.2, not 1950 x 1.2


def test_busy_cpus_are_flagged_not_changed():
    store = open_store()
    five_runs(store, cpus=4, cpu_s=600 * 3.9)
    recs = [r for r in insights.pipeline_insights(store, PIPE)['jobs'][0]['recommendations']
            if r['kind'] == 'cpus']
    assert recs and recs[0]['value'] is None and not recs[0]['auto']


def test_a_partition_with_a_much_shorter_wait_is_suggested():
    store = open_store()
    for i in range(4):
        add_run(store, f'r{i}', 1_000_000 + i * 3600,
                {'a': {'partition': 'big', 'queued': 1800},
                 'b': {'partition': 'small', 'queued': 60}})
    recs = {j['job']: j['recommendations'] for j in
            insights.pipeline_insights(store, PIPE)['jobs']}
    part = [r for r in recs['a'] if r['kind'] == 'partition']
    assert part and part[0]['value'] == 'small' and not part[0]['auto']
    assert not [r for r in recs['b'] if r['kind'] == 'partition']


def test_array_parallelism_is_sized_to_the_tasks():
    spec = OptimizeSpec()
    done = [{'busy_s': 100 * 600, 'tasks': 100}] * 3          # 100 tasks of 10 minutes
    rec = insights._array_parallel({'count': 100, 'slurm': '0-99%2'}, done, spec)
    assert rec['value'] == 17 and rec['current'] == 2          # about an hour
    assert insights._array_parallel({'count': 100, 'slurm': '0-99%17'}, done, spec) is None


def test_reuse_is_suggested_for_unchanged_work():
    store = open_store()
    add_run(store, 'r0', 1_000_000, {'prep': {'code': 'p'}, 'fit': {'code': 'f'}})
    add_run(store, 'r1', 1_100_000, {'prep': {'code': 'p'}, 'fit': {'code': 'f2'}})
    recs = {j['job']: j['recommendations'] for j in
            insights.pipeline_insights(store, PIPE)['jobs']}
    reuse = [r for r in recs['prep'] if r['kind'] == 'reuse']
    assert reuse and reuse[0]['value'] == 'r0' and not reuse[0]['auto']
    assert not [r for r in recs['fit'] if r['kind'] == 'reuse']


# ---------- applying at submit ----------

def tuner(store, mode, limits=None):
    return insights.Tuner(store, PIPE, OptimizeSpec(mode=mode), limits=limits)


def test_auto_applies_memory_time_and_cpus():
    store = open_store()
    five_runs(store, cpus=8, mem=16384, time=240, cpu_s=600 * 1.5)
    opts, req = tuner(store, 'auto').apply(
        'train', {'cpus_per_task': 8, 'memory_per_node': '16G', 'time_limit': 240}, 'c1')
    assert opts['memory_per_node'] == 2560 and opts['time_limit'] == 13
    assert opts['cpus_per_task'] == 2
    assert req['tuned']['memory'] == {'from': 16384, 'to': 2560, 'by': 'auto',
                                      'reason': req['tuned']['memory']['reason']}


def test_auto_keeps_applying_after_a_tuned_run():
    # found on the dev cluster: the run after a tuned one compared the recommendation
    # with that run's (tuned) request, saw no change, and asked for the manifest's again
    store = open_store()
    five_runs(store, mem=16384, time=240)
    tuned = {'memory': {'from': 16384, 'to': 2560, 'reason': 'p95', 'by': 'auto'},
             'time': {'from': 240, 'to': 13, 'reason': 'p95', 'by': 'auto'}}
    add_run(store, 'r9', 2_000_000, {'train': {'mem': 2560, 'time': 13, 'tuned': tuned}})
    opts, req = tuner(store, 'auto').apply('train', {'memory_per_node': 16384,
                                                     'time_limit': 240}, 'c1')
    assert opts['memory_per_node'] == 2560 and opts['time_limit'] == 13
    # and the report compares with the manifest's values, not the tuned ones
    recs = {r['kind']: r for r in insights.pipeline_insights(store, PIPE)['jobs'][0]
            ['recommendations']}
    assert recs['memory']['current'] == 16384


def test_suggest_and_off_change_nothing_on_their_own():
    store = open_store()
    five_runs(store, mem=16384)
    for mode in ('suggest', 'off'):
        opts, req = tuner(store, mode).apply('train', {'memory_per_node': 16384}, 'c1')
        assert opts == {'memory_per_node': 16384} and 'tuned' not in req


def test_new_code_has_no_history_to_tune_from():
    store = open_store()
    five_runs(store, mem=16384)
    opts, req = tuner(store, 'auto').apply('train', {'memory_per_node': 16384}, 'other')
    assert opts['memory_per_node'] == 16384


def test_limits_bound_auto_and_never_go_below_the_peak():
    store = open_store()
    five_runs(store, mem=16384, time=240)
    t = tuner(store, 'auto', limits={'memory_mb': {'min': 4096}, 'time_minutes': {'max': 5}})
    opts, req = t.apply('train', {'memory_per_node': 16384, 'time_limit': 240}, 'c1')
    assert opts['memory_per_node'] == 4096                     # raised to the minimum
    assert opts['time_limit'] == 240                           # 5 min is below the 10 seen
    assert 'time' in t.notes['train'][0]


def test_applied_values_win_in_suggest_mode_until_reset():
    store = open_store()
    five_runs(store, mem=16384, time=240)
    out = insights.apply_recommendations(store, PIPE, 'train', None, ['memory'], by='al')
    assert out == {'memory': 2560}
    opts, req = tuner(store, 'suggest').apply('train', {'memory_per_node': 16384,
                                                        'time_limit': 240}, 'c1')
    assert opts['memory_per_node'] == 2560 and opts['time_limit'] == 240
    assert req['tuned']['memory']['by'] == 'user'
    insights.reset(store, PIPE, 'train', None)
    opts, _ = tuner(store, 'suggest').apply('train', {'memory_per_node': 16384}, 'c1')
    assert opts['memory_per_node'] == 16384


def test_a_failure_after_a_change_pauses_tuning_for_the_job():
    store = open_store()
    five_runs(store, mem=16384)
    tuned = {'memory': {'from': 16384, 'to': 2560, 'reason': 'p95', 'by': 'auto'}}
    add_run(store, 'r9', 2_000_000, {'train': {'state': 'OUT_OF_MEMORY', 'mem': 2560,
                                               'tuned': tuned}})
    from catena.runs import Run
    run = Run.load('r9', store=store)
    job = run.job('train')
    assert insights.after_final(run, job, 'OUT_OF_MEMORY')
    assert not insights.after_final(run, job, 'OUT_OF_MEMORY')     # once
    row = store.tuning(PIPE)['train']
    assert row['paused'] and 'OUT_OF_MEMORY in run r9' in row['reason']
    ev = [e for e in store.events('r9', 'train') if e['kind'] == 'tuned']
    assert ev[0]['data']['changes'] == {'memory': {'from': 2560, 'to': 16384}}
    # paused: the manifest's value, even in auto
    opts, req = tuner(store, 'auto').apply('train', {'memory_per_node': 16384}, 'c1')
    assert opts['memory_per_node'] == 16384 and req['paused']
    insights.resume(store, PIPE, 'train', None)
    assert not store.tuning(PIPE)['train']['paused']


def test_a_failure_without_a_change_pauses_nothing():
    store = open_store()
    add_run(store, 'r9', 2_000_000, {'train': {'state': 'OUT_OF_MEMORY'}})
    from catena.runs import Run
    run = Run.load('r9', store=store)
    assert not insights.after_final(run, run.job('train'), 'OUT_OF_MEMORY')
    assert store.tuning(PIPE) == {}


# ---------- through a manifest, the CLI and the API ----------

OPT_PIPELINE = """
name: nightly
optimize: auto
job_options:
  - &big
    memory_per_node: 16G
    time_limit: 240
jobs:
  - clean:
      job_script: clean.py
      job: *big
"""


def test_a_manifest_in_auto_mode_asks_for_less(fake_cluster, tmp_path):
    from catena.jobs.factory import Manifest
    (tmp_path / 'clean.py').write_text('print(1)\n')
    path = write_manifest(tmp_path, fake_cluster.config, OPT_PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='first').open()
    code = m.job_codes['clean']
    assert m.pipeline == 'nightly' and 'tuned' not in m.requested['clean']
    store = open_store()
    for i in range(3):
        add_run(store, f'h{i}', 1_000_000 + i, {'clean': {'code': code, 'mem': 16384,
                                                          'time': 240}}, pipeline='nightly')
    m = Manifest(str(path), _submit=False, run_id='tuned1').open()
    assert m.requested['clean']['tuned']['memory']['to'] == 2560
    m.submit()
    body = fake_cluster.requests[-1]['job']
    assert body['memory_per_node']['number'] == 2560
    run = store.get_run('tuned1')
    assert run['pipeline'] == 'nightly' and run['optimize']['mode'] == 'auto'
    assert run['jobs'][0]['requested']['tuned']['memory']['from'] == 16384
    assert [e['data']['action'] for e in store.events('tuned1') if e['kind'] == 'tuned'] == \
        ['applied']


def test_optimize_shorthand_and_bad_mode():
    from catena.models import JobManifest
    assert JobManifest(cluster_profile='x', optimize='auto').optimize.mode == 'auto'
    assert JobManifest(cluster_profile='x', optimize=False).optimize.mode == 'off'
    with pytest.raises(ValueError):
        JobManifest(cluster_profile='x', optimize='always')


def test_cli(capsys):
    from catena.__main__ import main
    store = open_store()
    five_runs(store, cpus=8, mem=16384, time=240, cpu_s=600 * 1.5)
    assert main(['insights']) == 0
    assert 'proj/catena.yml' in capsys.readouterr().out
    assert main(['insights', 'proj/catena.yml']) == 0
    out = capsys.readouterr().out
    assert '16384 → 2560' in out and 'recommendations' in out
    assert main(['insights', 'catena', '--json']) == 0
    assert json.loads(capsys.readouterr().out)['jobs'][0]['job'] == 'train'
    assert main(['insights', 'catena', '--apply', 'train', '--only', 'memory']) == 0
    assert store.tuning(PIPE)['train']['overrides'] == {'memory': 2560}
    assert main(['insights', 'catena', '--reset', 'train']) == 0
    assert store.tuning(PIPE) == {}
    assert main(['insights', 'nothing']) == 1


def test_api():
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient
    from catena.server.app import create_app
    store = open_store()
    five_runs(store, cpus=8, mem=16384, time=240, cpu_s=600 * 1.5)
    api = TestClient(create_app(token=None))
    rows = api.get('/api/v1/pipelines').json()
    assert rows[0]['pipeline'] == PIPE and rows[0]['runs'] == 5
    r = api.get('/api/v1/pipelines/proj/catena.yml/insights').json()
    assert r['jobs'][0]['recommendations'][0]['kind'] == 'memory'
    assert api.get(f'/api/v1/pipelines/{PIPE}/insights').status_code == 200
    assert api.get('/api/v1/pipelines/nope/insights').status_code == 404
    r = api.post('/api/v1/pipelines/proj/catena.yml/jobs/train/apply', json={'kinds': ['time']})
    assert r.json()['overrides'] == {'time': 13}
    assert api.post('/api/v1/pipelines/proj/catena.yml/jobs/train/resume').json()['paused'] is False
    assert api.post('/api/v1/pipelines/proj/catena.yml/jobs/train/reset').json()['reset']
    actions = [a['action'] for a in store.list_audit()]
    assert {'insights.apply', 'insights.resume', 'insights.reset'} <= set(actions)


def test_mcp_tools():
    pytest.importorskip('fastapi')
    from catena import mcp
    store = open_store()
    five_runs(store, mem=16384)
    tools = mcp.Tools(mcp.connect(None, None))
    assert tools.list_pipelines()[0]['name'] == 'proj/catena.yml'
    r = tools.pipeline_insights('proj/catena.yml', job='train')
    assert r['jobs'][0]['job'] == 'train'
