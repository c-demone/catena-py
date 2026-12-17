# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.7.0: cancel a run, retry from the failed step, run part of a manifest."""
import pyarrow.dataset as ds
import pytest

from catena import Manifest
from catena.__main__ import main
from catena.runs import Run

from conftest import write_manifest

THREE = """
jobs:
  - clean:
      job_script: clean.py
      outputs: {rates: {kind: table}}
  - stats:
      job_script: stats.sh
      inputs: {rates: clean.rates}
      outputs: {summary: {kind: blob}}
  - report:
      job_script: report.sh
      inputs: {summary: stats.summary}
      outputs: {pdf: {kind: blob}}
"""


def three_scripts(tmp_path, stats_exit=0):
    (tmp_path / 'clean.py').write_text(
        "import pyarrow as pa\nimport lux\n"
        "lux.put_table('rates', pa.table({'v': list(range(10))}))\n")
    (tmp_path / 'stats.sh').write_text(
        '#!/bin/bash\nmkdir -p "$LUX_OUT_SUMMARY"\n'
        'echo "$LUX_IN_RATES" > "$LUX_OUT_SUMMARY/from.txt"\n'
        f'exit {stats_exit}\n')
    (tmp_path / 'report.sh').write_text(
        '#!/bin/bash\nmkdir -p "$LUX_OUT_PDF"\n'
        'cat "$LUX_IN_SUMMARY/from.txt" > "$LUX_OUT_PDF/source.txt"\n')


def run_all(path, run_id):
    m = Manifest(str(path), _submit=False, run_id=run_id).open()
    m.submit()
    m.jobs.wait(poll_time=0)
    m.run.refresh()
    return m


def submitted_names(fake_cluster, since=0):
    return [rec['name'] for jid, rec in sorted(fake_cluster.jobs.items()) if jid >= since]


# ---------- cancel ----------

def test_cancel_a_whole_run(fake_cluster, tmp_path):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    m = Manifest(str(path), _submit=False, run_id='c1').open()
    m.submit()
    for rec in fake_cluster.jobs.values():           # pretend they're still queued
        rec['state'] = 'PENDING'
    run = Run.load('c1')
    assert run.cancel() == ['clean', 'stats', 'report']
    assert run.status == 'CANCELLED'
    assert {rec['state'] for rec in fake_cluster.jobs.values()} == {'CANCELLED'}
    assert run.events()[-2]['kind'] == 'run_cancelled'
    assert run.cancel() == []                         # nothing left to cancel


def test_cancel_cli(fake_cluster, tmp_path, capsys):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    m = Manifest(str(path), _submit=False, run_id='c2').open()
    m.submit()
    for rec in fake_cluster.jobs.values():
        rec['state'] = 'RUNNING'
    assert main(['cancel', 'c2']) == 0
    assert 'cancelled 3 job(s)' in capsys.readouterr().out


# ---------- retry ----------

def test_retry_reruns_the_failed_step_and_after_reusing_the_rest(fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    first = run_all(path, 'r1')
    assert {j.name: j.state for j in first.run.jobs} == \
        {'clean': 'COMPLETED', 'stats': 'FAILED', 'report': 'SKIPPED'}
    assert first.run.status == 'FAILED'

    three_scripts(tmp_path, stats_exit=0)             # the fix
    before = fake_cluster.next_id
    retry = Manifest.retry_of(Run.load('r1'), run_id='r2').open()
    retry.submit()
    retry.jobs.wait(poll_time=0)
    run = retry.run
    run.refresh()

    # clean is not submitted again; stats and report are
    assert submitted_names(fake_cluster, before) == ['stats', 'report']
    states = {j.name: j.state for j in run.jobs}
    assert states == {'clean': 'REUSED', 'stats': 'COMPLETED', 'report': 'COMPLETED'}
    assert run.job('clean').reused_from == 'r1'
    assert run.record['parent_run'] == 'r1' and run.status == 'COMPLETED'
    # stats read clean's output from the first run's folder, nothing was copied
    lux = tmp_path / 'lux'
    assert (lux / 'r2' / 'stats' / 'summary' / 'from.txt').read_text().strip() == \
        str(lux / 'r1' / 'clean' / 'rates')
    assert not (lux / 'r2' / 'clean').exists()
    # stats doesn't wait on a Slurm job for clean
    stats_req = fake_cluster.jobs[before]['body']['job']
    assert not stats_req.get('dependency')
    assert any(e['kind'] == 'job_reused' for e in run.events('clean'))


def test_retry_of_a_retry_reuses_from_the_run_that_made_the_data(fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    run_all(path, 'q1')
    second = Manifest.retry_of(Run.load('q1'), run_id='q2').open()   # still failing
    second.submit()
    second.jobs.wait(poll_time=0)
    second.run.refresh()
    three_scripts(tmp_path, stats_exit=0)
    third = Manifest.retry_of(Run.load('q2'), run_id='q3').open()
    third.submit()
    third.jobs.wait(poll_time=0)
    run = third.run
    run.refresh()
    assert run.job('clean').reused_from == 'q1'       # not q2, which has no data
    assert run.status == 'COMPLETED'


def test_retry_with_nothing_to_do(fake_cluster, tmp_path, capsys):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    run_all(path, 'ok1')
    with pytest.raises(ValueError, match='nothing to retry'):
        Manifest.retry_of(Run.load('ok1')).open()
    assert main(['retry', 'ok1']) == 1
    assert 'nothing to retry' in capsys.readouterr().out


def test_retry_cli_and_moved_manifest(fake_cluster, tmp_path, capsys):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    run_all(path, 'm1')
    three_scripts(tmp_path)
    moved = path.with_name('moved.yml')
    path.rename(moved)
    assert main(['retry', 'm1']) == 1
    assert 'no longer at' in capsys.readouterr().out
    assert main(['retry', 'm1', '--manifest', str(moved), '--run-id', 'm2']) == 0
    out = capsys.readouterr().out
    assert 'reusing outputs of clean' in out and 'm1' in out
    assert Run.load('m2').job('clean').state == 'REUSED'


# ---------- run part of a manifest ----------

def test_run_one_node_with_upstream_outputs_from_latest(fake_cluster, tmp_path):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    run_all(path, 'p1')
    before = fake_cluster.next_id
    m = Manifest(str(path), _submit=False, run_id='p2', only=['stats'],
                 from_run='latest').open()
    m.submit()
    m.jobs.wait(poll_time=0)
    assert submitted_names(fake_cluster, before) == ['stats']
    run = m.run
    run.refresh()
    # report isn't needed by stats; it's still shown, reused, since p1 has it
    assert {j.name: j.state for j in run.jobs} == \
        {'clean': 'REUSED', 'stats': 'COMPLETED', 'report': 'REUSED'}
    assert run.status == 'COMPLETED'


def test_run_from_a_node_downstream(fake_cluster, tmp_path):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    run_all(path, 'd1')
    before = fake_cluster.next_id
    assert main(['run', str(path), '--only', 'stats', '--downstream',
                 '--from-run', 'd1', '--run-id', 'd2']) == 0
    assert submitted_names(fake_cluster, before) == ['stats', 'report']
    # report waits on the new stats job, as usual
    assert fake_cluster.jobs[before + 1]['body']['job']['dependency'] == f'afterok:{before}'
    out = tmp_path / 'lux' / 'd2' / 'report' / 'pdf' / 'source.txt'
    assert out.read_text().strip() == str(tmp_path / 'lux' / 'd1' / 'clean' / 'rates')


def test_partial_run_errors_say_what_to_do(fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    with pytest.raises(ValueError, match="clean must run first.*--from-run"):
        Manifest(str(path), _submit=False, only=['stats']).open()
    with pytest.raises(ValueError, match="no job named 'nope'"):
        Manifest(str(path), _submit=False, only=['nope'], from_run='x').open()
    with pytest.raises(ValueError, match='name the jobs to run with --only'):
        Manifest(str(path), _submit=False, from_run='x').open()
    with pytest.raises(ValueError, match='no earlier run'):
        Manifest(str(path), _submit=False, only=['stats'], from_run='latest').open()
    run_all(path, 'e1')                               # stats failed there
    with pytest.raises(ValueError, match=r"no outputs to reuse for: stats \(FAILED\)"):
        Manifest(str(path), _submit=False, only=['report'], from_run='e1').open()
    # the data was deleted since
    import shutil
    shutil.rmtree(tmp_path / 'lux' / 'e1' / 'clean')
    with pytest.raises(ValueError, match="gone or incomplete; run 'clean' again"):
        Manifest(str(path), _submit=False, only=['stats'], from_run='e1').open()


def test_plain_runs_are_unchanged(fake_cluster, tmp_path):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    m = run_all(path, 'u1')
    assert m.run.record['parent_run'] is None
    assert all(j.reused_from is None for j in m.run.jobs)
    assert ds.dataset(str(tmp_path / 'lux' / 'u1' / 'clean' / 'rates'),
                      format='parquet').count_rows() == 10


# ---------- API ----------

fastapi = pytest.importorskip('fastapi')


@pytest.fixture
def api(fake_cluster):
    from fastapi.testclient import TestClient
    from catena.server.app import create_app
    return TestClient(create_app(token=None, poll=0.5))


def test_api_partial_run_and_retry(api, fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=1)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    r = api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'a1'})
    assert r.status_code == 201, r.text
    api.get('/api/v1/runs/a1')                       # refresh: stats failed, report skipped

    three_scripts(tmp_path)
    r = api.post('/api/v1/runs/a1/retry', json={'run_id': 'a2'})
    assert r.status_code == 201, r.text
    assert r.json()['parent_run'] == 'a1'
    detail = api.get('/api/v1/runs/a2').json()
    assert {n['id']: n['data']['state'] for n in detail['dag']['nodes']} == \
        {'clean': 'REUSED', 'stats': 'COMPLETED', 'report': 'COMPLETED'}

    r = api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'a3',
                                       'only': ['report'], 'from_run': 'a2'})
    assert r.status_code == 201, r.text
    assert r.json()['counts']['REUSED'] == 2         # the new job's state comes with a refresh
    assert api.get('/api/v1/runs/a3').json()['run']['counts'] == {'REUSED': 2, 'COMPLETED': 1}

    assert api.post('/api/v1/runs', json={'path': str(path), 'downstream': True}).status_code == 422
    r = api.post('/api/v1/runs', json={'path': str(path), 'only': ['stats']})
    assert r.status_code == 422 and '--from-run' in r.json()['detail']
    r = api.post('/api/v1/runs/a3/retry')
    assert r.status_code == 422 and 'nothing to retry' in r.json()['detail']


# ---------- timeouts and automatic retries ----------

RETRY = """
jobs:
  - flaky:
      job_script: flaky.sh
      retries: 2
      retry_delay: 0
      outputs: {out: {kind: blob}}
"""


def test_failed_attempt_is_retried_in_the_same_job(fake_cluster, tmp_path):
    counter = tmp_path / 'attempts'
    (tmp_path / 'flaky.sh').write_text(
        '#!/bin/bash\nmkdir -p "$LUX_OUT_OUT"\n'
        f'echo x >> {counter}\n'
        'echo partial > "$LUX_OUT_OUT/attempt-$(wc -l < ' + str(counter) + ')"\n'
        f'[ "$(wc -l < {counter})" -ge 2 ]\n')
    path = write_manifest(tmp_path, fake_cluster.config, RETRY)
    m = run_all(path, 't1')
    assert {j.name: j.state for j in m.run.jobs} == {'flaky': 'COMPLETED'}
    assert len(fake_cluster.jobs) == 1                       # one Slurm job, two attempts
    assert counter.read_text().count('x') == 2
    out = tmp_path / 'lux' / 't1' / 'flaky' / 'out'
    assert not (out / 'attempt-1').exists() and (out / 'attempt-2').exists()
    kinds = [e['kind'] for e in m.run.events('flaky')]
    assert 'attempt_failed' in kinds
    failed = [e for e in m.run.events('flaky') if e['kind'] == 'attempt_failed'][0]
    assert failed['data'] == {'attempt': 1, 'exit_code': 1}
    assert 'attempt 1 of 3 failed (exit 1)' in fake_cluster.jobs[100]['stderr']


def test_retries_run_out(fake_cluster, tmp_path):
    (tmp_path / 'flaky.sh').write_text('#!/bin/bash\nexit 7\n')
    path = write_manifest(tmp_path, fake_cluster.config, RETRY)
    m = run_all(path, 't2')
    assert m.run.job('flaky').state == 'FAILED'
    assert fake_cluster.jobs[100]['returncode'] == 7
    assert fake_cluster.jobs[100]['stderr'].count('failed (exit 7)') == 2


def test_timeout_stops_an_attempt(fake_cluster, tmp_path):
    (tmp_path / 'slow.sh').write_text('#!/bin/bash\nsleep 20\n')
    path = write_manifest(tmp_path, fake_cluster.config, """
jobs:
  - slow:
      job_script: slow.sh
      timeout: 1s
""")
    m = run_all(path, 't3')
    assert m.run.job('slow').state == 'FAILED'
    assert fake_cluster.jobs[100]['returncode'] == 124
    assert "'slow' timed out after 1s" in fake_cluster.jobs[100]['stderr']


def test_durations_and_limits():
    from catena.models.job_manifest import JobOptions, parse_duration
    assert [parse_duration(v) for v in (90, '90', '90s', '30m', '2h', '1h30m', '1d')] == \
        [90, 90, 90, 1800, 7200, 5400, 86400]
    assert parse_duration('0', allow_zero=True) == 0
    for bad in ('', 'soon', '-5', '0', '1x'):
        with pytest.raises(ValueError):
            parse_duration(bad)
    with pytest.raises(ValueError, match='between 0 and 20'):
        JobOptions(retries=50)
    assert JobOptions(timeout='2h', retry_delay='1m').timeout == 7200


def test_options_without_retries_leave_the_driver_unchanged():
    from catena.lib.lux import wrap_script
    assert wrap_script('#!/bin/bash\necho hi\n', 't', None) == '#!/bin/bash\necho hi\n'
    wrapped = wrap_script('#!/bin/bash\necho hi\n', 't', None, timeout=60)
    assert 'timeout --kill-after=30 60 "${catena_cmd[@]}"' in wrapped and 'catena_attempt' not in wrapped
