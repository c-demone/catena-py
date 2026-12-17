# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.7.1: Slurm job arrays and parameter sweeps."""
import json

import pyarrow.dataset as ds
import pytest

from catena import Manifest
from catena.__main__ import main
from catena.executors import array_state
from catena.lib.slurmrest import parse_job_state
from catena.models.job_manifest import array_spec
from catena.runs import Run

from conftest import write_manifest

SWEEP = """
jobs:
  - sweep:
      job_script: train.py
      array:
        lr: [0.1, 0.01]
        layers: [2, 4]
      array_parallel: 2
      outputs: {scores: {kind: table}}
  - best:
      job_script: best.py
      inputs: {scores: sweep.scores}
      outputs: {pick: {kind: table}}
"""


def sweep_scripts(tmp_path, fail_task=None):
    fail = (f"if os.environ['CATENA_ARRAY_INDEX'] == '{fail_task}':\n"
            f"    print('boom', file=sys.stderr); sys.exit(7)\n") if fail_task is not None else ''
    (tmp_path / 'train.py').write_text(
        "import json, os, sys\nimport pyarrow as pa\nimport lux\n" + fail +
        "p = json.loads(os.environ['CATENA_PARAMS'])\n"
        "print('training', os.environ['CATENA_ARRAY_INDEX'], 'of', os.environ['CATENA_ARRAY_COUNT'],"
        " os.environ['CATENA_PARAM_LR'], os.environ['CATENA_PARAM_LAYERS'])\n"
        "lux.put_table('scores', pa.table({'task': [int(os.environ['CATENA_ARRAY_INDEX'])],"
        " 'lr': [p['lr']], 'layers': [p['layers']], 'score': [p['lr'] * p['layers']]}))\n")
    (tmp_path / 'best.py').write_text(
        "import lux\n"
        "t = lux.get_table('scores', to='arrow')\n"
        "assert t.num_rows == 4, t.num_rows\n"
        "lux.put_table('pick', t.sort_by([('score', 'descending')]).slice(0, 1))\n")


def run_sweep(fake_cluster, tmp_path, run_id, fail_task=None):
    sweep_scripts(tmp_path, fail_task)
    path = write_manifest(tmp_path, fake_cluster.config, SWEEP)
    m = Manifest(str(path), _submit=False, run_id=run_id).open()
    m.submit()
    run = Run.load(run_id)
    run.refresh()
    run.refresh()
    return m, run


# ---------- the manifest ----------

def test_array_spec_forms():
    assert array_spec(3).indices == [0, 1, 2] and array_spec(3).slurm == '0-2'
    assert array_spec('8').slurm == '0-7'
    r = array_spec('1-7:2,10', parallel=2)
    assert r.indices == [1, 3, 5, 7, 10] and r.slurm == '1-7:2,10%2'
    s = array_spec({'lr': [0.1, 0.01], 'seed': [1, 2, 3]})
    assert s.count == 6 and s.params[5] == {'lr': 0.01, 'seed': 3} and s.slurm == '0-5'
    listed = array_spec([{'lr': 0.1}, {'lr': 0.5, 'tag': 'x'}])
    assert listed.params == {0: {'lr': 0.1}, 1: {'lr': 0.5, 'tag': 'x'}}
    assert array_spec(None) is None


@pytest.mark.parametrize('value, message', [
    (0, 'at least one task'), ('a-b', "can't read"), ('5-2', 'bad range'),
    ({'lr': 0.1}, 'needs a list'), ({'my-lr': [1]}, 'parameter name'),
    ({'lr': [[1, 2]]}, 'string, number'), ([1, 2], 'one mapping'), (20000, 'more than'),
])
def test_array_spec_errors(value, message):
    with pytest.raises(ValueError, match=message):
        array_spec(value)


def test_array_parallel_needs_an_array(fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - a:\n      command: 'true'\n      array_parallel: 2\n")
    (tmp_path / 'x').write_text('')
    with pytest.raises(ValueError, match='array_parallel is set'):
        m = Manifest(str(path), _submit=False).open()
        m.jobs[0]


def test_bad_array_fails_when_the_manifest_is_read(fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - a:\n      command: 'true'\n      array: {lr: 3}\n")
    with pytest.raises(Exception, match='needs a list'):
        Manifest(str(path)).plan()


# ---------- states ----------

def test_array_state():
    assert array_state(['PENDING', 'PENDING']) == 'PENDING'
    assert array_state(['COMPLETED', 'PENDING']) == 'RUNNING'
    assert array_state(['RUNNING', 'PENDING']) == 'RUNNING'
    assert array_state(['COMPLETED', 'COMPLETED']) == 'COMPLETED'
    assert array_state(['COMPLETED', 'TIMEOUT', 'FAILED']) == 'FAILED'
    assert array_state(['COMPLETED', 'CANCELLED']) == 'CANCELLED'
    assert array_state([]) is None


def test_parse_job_state_of_an_array():
    n = lambda v: {'set': True, 'infinite': False, 'number': v}
    data = {'jobs': [
        {'array_job_id': n(50), 'array_task_id': n(0), 'job_state': ['COMPLETED']},
        {'array_job_id': n(50), 'array_task_id': {'set': False}, 'job_state': ['PENDING'],
         'array_task_string': '1-3%1'},
    ]}
    assert parse_job_state(data) == 'RUNNING'
    assert parse_job_state({'jobs': [{'array_job_id': n(0), 'job_state': ['FAILED']}]}) == 'FAILED'


def test_unstarted_tasks_are_pending():
    from catena.executors.slurm import parse_jobs
    n = lambda v: {'set': True, 'infinite': False, 'number': v}
    d = parse_jobs([
        {'job_id': 61, 'array_job_id': n(60), 'array_task_id': n(0), 'job_state': ['RUNNING'],
         'name': 's', 'standard_output': '/logs/s-%A_%a.out'},
        {'job_id': 60, 'array_job_id': n(60), 'array_task_id': {'set': False},
         'job_state': ['PENDING'], 'array_task_string': '1-3%2', 'name': 's'},
    ])
    assert d.job_id == 60 and d.state == 'RUNNING'
    assert [(t['index'], t['state']) for t in d.array_tasks] == \
        [(0, 'RUNNING'), (1, 'PENDING'), (2, 'PENDING'), (3, 'PENDING')]
    assert d.stdout == '/logs/s-60_%a.out'
    assert d.array_counts() == {'RUNNING': 1, 'PENDING': 3}


# ---------- a sweep on the cluster ----------

def test_a_sweep_runs_every_combination(fake_cluster, tmp_path):
    m, run = run_sweep(fake_cluster, tmp_path, 'a1')
    body = fake_cluster.jobs[100]['body']['job']
    assert body['array'] == '0-3%2'
    assert body['standard_output'].endswith('sweep-%A_%a.out')
    assert run.status == 'COMPLETED'
    sweep = run.job('sweep')
    assert sweep.state == 'COMPLETED' and sweep.array['count'] == 4
    assert sweep.array['params']['3'] == {'lr': 0.01, 'layers': 4}
    assert sweep.task_counts() == {'COMPLETED': 4}
    d = sweep.details()
    assert [t['index'] for t in d.array_tasks] == [0, 1, 2, 3]
    assert d.usage.cpu_seconds == 8 and d.usage.peak_memory_mb == 13
    # each task got its own parameters and wrote its own part of the output
    root = tmp_path / 'lux' / 'a1' / 'sweep' / 'scores'
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == \
        ['task-0', 'task-1', 'task-2', 'task-3']
    meta = json.loads((root / '_lux.json').read_text())
    assert meta['kind'] == 'table' and meta['rows'] == 4
    assert 'training 2 of 4 0.01 2' in sweep.logs(task=2)
    assert 'training 0 of 4 0.1 2' in sweep.logs()
    # the child read all four parts as one table
    pick = ds.dataset(str(tmp_path / 'lux' / 'a1' / 'best' / 'pick')).to_table().to_pylist()
    assert pick == [{'task': 1, 'lr': 0.1, 'layers': 4, 'score': 0.4}]
    events = [e for e in run.events('sweep') if e['source'] == 'driver']
    assert {e['data'].get('array_task') for e in events if e['kind'] == 'started'} == {0, 1, 2, 3}


def test_a_failed_task_fails_the_array(fake_cluster, tmp_path, capsys):
    m, run = run_sweep(fake_cluster, tmp_path, 'a2', fail_task=2)
    sweep = run.job('sweep')
    assert sweep.state == 'FAILED'
    assert run.job('best').state == 'SKIPPED'
    assert sweep.task_counts() == {'COMPLETED': 3, 'FAILED': 1}
    # the whole output is never sealed with a part missing
    assert not (tmp_path / 'lux' / 'a2' / 'sweep' / 'scores' / '_lux.json').exists()
    assert 'boom' in sweep.logs('err')                 # the failed task's log by default
    assert main(['logs', 'a2', 'sweep', '--task', '1']) == 0
    assert 'training 1 of 4' in capsys.readouterr().out


def test_logs_of_a_plain_job_take_no_task(fake_cluster, tmp_path):
    m, run = run_sweep(fake_cluster, tmp_path, 'a3')
    with pytest.raises(KeyError, match='not a job array'):
        run.job('best').logs(task=1)


def test_a_count_array_without_outputs(fake_cluster, tmp_path):
    (tmp_path / 'echo.sh').write_text('#!/bin/bash\necho "task $CATENA_ARRAY_INDEX of $CATENA_ARRAY_COUNT"\n')
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - many:\n      job_script: echo.sh\n      array: '2-6:2'\n")
    m = Manifest(str(path), _submit=False, run_id='a4').open()
    m.submit()
    run = Run.load('a4')
    run.refresh()
    assert run.job('many').task_counts() == {'COMPLETED': 3}
    assert run.job('many').logs(task=4).strip() == 'task 4 of 3'


def test_driver_without_params_has_no_case():
    from catena.lib.lux import wrap_script
    w = wrap_script('#!/bin/bash\ntrue\n', 't', None, array=array_spec(4))
    assert 'CATENA_ARRAY_COUNT=4' in w and 'case ' not in w
    w = wrap_script('#!/bin/bash\ntrue\n', 't', None, array=array_spec({'name': ["it's", True]}))
    assert "CATENA_PARAM_NAME='it'\"'\"'s'" in w and 'CATENA_PARAM_NAME=true' in w


def test_status_and_show_list_the_tasks(fake_cluster, tmp_path, capsys):
    run_sweep(fake_cluster, tmp_path, 'a5', fail_task=0)
    assert main(['status', 'a5']) == 0
    out = capsys.readouterr().out
    assert '3/4 tasks' in out and '1 failed' in out
    assert main(['show', 'a5', '--no-refresh']) == 0
    out = capsys.readouterr().out
    assert 'sweep · array tasks' in out and 'lr=0.01 layers=4' in out
