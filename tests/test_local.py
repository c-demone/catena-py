# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.7.1: the local executor (--cluster local)."""
import os
import time

import pyarrow.dataset as ds
import pytest

from catena import Manifest
from catena.__main__ import main
from catena.executors import executor_for
from catena.executors.local import LocalExecutor, read_state
from catena.jobs.local import merge_env
from catena.runs import Run

from conftest import write_manifest
from test_operations import THREE, three_scripts

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='the local executor needs POSIX')


def run_local(path, run_id, **kw):
    m = Manifest(str(path), _submit=False, run_id=run_id, cluster='local', **kw).open()
    m.submit()
    run = Run.load(run_id)
    run.wait(poll=0.2)
    return m, run


def test_a_pipeline_runs_on_this_machine(fake_cluster, tmp_path):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    m, run = run_local(path, 'l1')
    assert fake_cluster.jobs == {}                       # nothing went to Slurm
    assert run.status == 'COMPLETED'
    assert [j.state for j in run.jobs] == ['COMPLETED'] * 3
    assert all(str(j.jobid).startswith('local-') for j in run.jobs)
    assert run.record['profile'].split('@')[0] == 'local'
    rows = ds.dataset(str(tmp_path / 'lux' / 'l1' / 'clean' / 'rates')).to_table().num_rows
    assert rows == 10
    t = {r['job']: r for r in run.timeline()}
    assert t['clean']['cpu_seconds'] > 0 and t['clean']['peak_memory_mb'] > 1
    assert t['stats']['started'] >= t['clean']['ended']  # afterok was respected
    kinds = [e['kind'] for e in run.events('clean') if e['source'] == 'driver']
    assert kinds[0] == 'started' and 'output_sealed' in kinds
    assert isinstance(executor_for('local'), LocalExecutor)


def test_a_failure_skips_what_comes_after(fake_cluster, tmp_path):
    three_scripts(tmp_path, stats_exit=3)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    m, run = run_local(path, 'l2')
    assert [j.state for j in run.jobs] == ['COMPLETED', 'FAILED', 'SKIPPED']
    assert run.status == 'FAILED'
    assert run.job('stats').details().exit_code == 3


def test_an_array_runs_locally(fake_cluster, tmp_path):
    from test_arrays import SWEEP, sweep_scripts
    sweep_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, SWEEP)
    m, run = run_local(path, 'l3')
    sweep = run.job('sweep')
    assert run.status == 'COMPLETED', sweep.logs('err')
    assert sweep.task_counts() == {'COMPLETED': 4}
    assert 'training 3 of 4 0.01 4' in sweep.logs(task=3)
    assert run.job('best').state == 'COMPLETED'


def test_cancel_a_local_run(fake_cluster, tmp_path):
    (tmp_path / 'slow.sh').write_text('#!/bin/bash\nsleep 60\n')
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - slow:\n      job_script: slow.sh\n"
                          "  - after:\n      command: 'true'\n"
                          "      dependencies: {afterok: slow}\n")
    m = Manifest(str(path), _submit=False, run_id='l4', cluster='local').open()
    m.submit()
    run = Run.load('l4')
    deadline = time.time() + 10
    while run.refresh(events=False)['slow'] != 'RUNNING' and time.time() < deadline:
        time.sleep(0.1)
    pid = read_state(run.job('slow').jobid)['pid']
    assert sorted(run.cancel()) == ['after', 'slow']
    assert run.status == 'CANCELLED'
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_modules_are_skipped_without_a_module_system(fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - m:\n      command: 'echo ran'\n"
                          "      env_modules: [gcc/12]\n")
    m, run = run_local(path, 'l5')
    assert run.job('m').state == 'COMPLETED'
    assert 'not loading gcc/12' in run.job('m').logs('err')


def test_scripts_on_the_cluster_cant_run_locally(fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - c:\n      job_script: 'cluster:/home/me/x.py'\n")
    with pytest.raises(ValueError, match='only run scripts on this machine'):
        Manifest(str(path), _submit=False, cluster='local').open()


def test_outputs_of_a_cluster_run_are_not_here(fake_cluster, tmp_path):
    from catena.store import open_store
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    open_store().add_run({'run_id': 'r-remote', 'manifest': str(path), 'profile': 'hpc',
                          'cluster_profile': 'hpc', 'lux_root': '/cluster/lux', 'remote': True,
                          'jobs': [{'name': 'clean', 'jobid': 5, 'state': 'COMPLETED'}]})
    with pytest.raises(ValueError, match='its outputs are on the cluster'):
        Manifest(str(path), _submit=False, cluster='local', only=['stats'],
                 from_run='r-remote').open()


def test_the_cli_runs_locally(fake_cluster, tmp_path, capsys):
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    assert main(['run', str(path), '--cluster', 'local', '--wait', '--poll', '0']) == 0
    assert 'all 3 jobs completed' in capsys.readouterr().out


def test_local_needs_no_catena_config(fake_cluster, tmp_path):
    (tmp_path / 'hi.sh').write_text('#!/bin/bash\necho hi\n')
    path = tmp_path / 'p.yml'
    path.write_text(f"cluster_profile: local\nlux_root: {tmp_path / 'lux'}\n"
                    "jobs:\n  - hi:\n      job_script: hi.sh\n")
    m = Manifest(str(path), _submit=False, run_id='l6').open()
    m.submit()
    run = Run.load('l6')
    run.wait(poll=0.2)
    assert run.job('hi').logs().strip() == 'hi'


def test_merge_env():
    assert merge_env({'PATH': '/bin'}, {'PATH': ':/opt/bin', 'A': 'x', 'B': '/b:'}) == \
        {'PATH': '/bin:/opt/bin', 'A': 'x', 'B': '/b'}
    assert merge_env({'PATH': '/bin'}, {'PATH': '/opt:'}) == {'PATH': '/opt:/bin'}
