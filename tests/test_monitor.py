# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.4.0: run store, executors, Run API, driver events, show/events/logs."""
import json
import time
from pathlib import Path

import pytest

from catena import Manifest
from catena.__main__ import main
from catena.executors import JobDetails, expand_log_path
from catena.executors.slurm import parse_accounting, parse_job
from catena.lib.files import NoFiles, FileAccessError, files_for
from catena.runs import Run, RunNotFound
from catena.store import RunStore, open_store

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts

DATA = Path(__file__).parent / 'data'


@pytest.fixture
def out(monkeypatch):
    from io import StringIO
    from rich.console import Console
    import catena.__main__ as cli
    buf = StringIO()
    monkeypatch.setattr(cli, 'console', Console(file=buf, width=220, color_system=None))
    return buf


def run_pipeline(fake_cluster, tmp_path, run_id='m1', report_exit=0):
    scripts(tmp_path, report_exit=report_exit)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    m = Manifest(str(path), _submit=False, run_id=run_id).open()
    m.submit()
    return m


# ---------- parsing real slurmrestd answers (Slurm 25.11, API v0.0.44) ----------

def test_parse_real_job():
    d = parse_job(json.loads((DATA / 'slurm-25.11-job.json').read_text())['jobs'][0])
    assert (d.job_id, d.name, d.state, d.nodes, d.exit_code) == (12, 'clean', 'COMPLETED', 'slurm', 0)
    assert d.end_time - d.start_time == 1 and d.memory_mb == 256 and d.time_limit_minutes == 5
    assert d.stdout == '/home/catena/lux/det2/_catena/logs/clean-12.out'   # %j filled in
    assert d.reason is None and d.source == 'scheduler'


def test_parse_real_accounting():
    d = parse_accounting(json.loads((DATA / 'slurm-25.11-slurmdb-job.json').read_text())['jobs'][0])
    assert d.source == 'accounting' and d.state == 'COMPLETED' and d.account == 'default'
    assert d.usage.cpu_seconds == pytest.approx(0.3487, abs=1e-3)   # from the steps
    assert d.usage.elapsed_seconds == 9 and d.usage.peak_memory_mb is None


def test_parse_old_api_shapes():
    d = parse_job({'job_id': 7, 'job_state': 'FAILED', 'exit_code': '2:0',
                   'submit_time': 100, 'start_time': 110, 'end_time': 0, 'nodes': 'n1'})
    assert (d.state, d.exit_code, d.signal, d.end_time) == ('FAILED', 2, None, None)


def test_expand_log_path():
    assert expand_log_path('/l/%x-%j.%u.out', 42, 'clean', 'chris') == '/l/clean-42.chris.out'
    assert expand_log_path('/l/100%%-%j', 3) == '/l/100%-3'


# ---------- store ----------

def test_store_events_and_states(tmp_path):
    store = RunStore(tmp_path / 'db.sqlite')
    store.add_run({'run_id': 'r', 'profile': 'p', 'lux_root': '/l', 'submitted': 1000.0,
                   'jobs': [{'name': 'a', 'jobid': 5, 'depends_on': {}}, {'name': 'b', 'jobid': None}]})
    assert store.record_state('r', 'a', 'RUNNING') and not store.record_state('r', 'a', 'RUNNING')
    store.record_state('r', 'a', 'COMPLETED')
    assert store.add_event('r', 'a', 'started', {'host': 'n1'}, ts=1001.5, source='driver')
    assert not store.add_event('r', 'a', 'started', {'host': 'n1'}, ts=1001.5, source='driver')
    store.finish_run('r', 'COMPLETED')
    kinds = [(e['job'], e['kind']) for e in store.events('r')]
    assert kinds == [(None, 'run_submitted'), ('a', 'job_submitted'), ('a', 'started'),
                     ('a', 'state_changed'), ('a', 'state_changed'), (None, 'run_finished')]
    assert store.get_run('r')['status'] == 'COMPLETED'
    assert store.find_run('latest') == 'r' and store.find_run('nope') is None


@pytest.mark.sqlite_only            # the v0.1-v0.3 JSON records only go to a SQLite store
def test_old_json_records_are_imported_once(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    (home / 'runs').mkdir(parents=True)
    (home / 'runs' / 'old1.json').write_text(json.dumps({
        'run_id': 'old1', 'profile': 'p', 'lux_root': '/l', 'submitted': '2026-11-30T10:00:00-0500',
        'jobs': [{'name': 'a', 'jobid': 9, 'depends_on': {}}]}))
    monkeypatch.setenv('CATENA_HOME', str(home))
    store = open_store()
    assert store.get_run('old1')['jobs'][0]['jobid'] == '9'
    store.close()
    (home / 'runs' / 'old2.json').write_text(json.dumps({'run_id': 'old2', 'jobs': []}))
    assert open_store().get_run('old2') is None          # imported once, not every start


# ---------- Run ----------

def test_run_refresh_details_usage_and_finish(fake_cluster, tmp_path):
    m = run_pipeline(fake_cluster, tmp_path)
    run = Run.load('m1')
    assert run.refresh() == {'clean': 'COMPLETED', 'report': 'COMPLETED'}
    assert run.status == 'COMPLETED' and run.done
    d = run.job('clean').details()
    assert d.exit_code == 0 and d.nodes == 'fake-node' and d.usage.cpu_seconds == 1.5
    assert d.usage.peak_memory_mb == 64
    row = run.timeline()[1]
    assert row['job'] == 'report' and row['run_seconds'] is not None and row['cpu_seconds'] == 1.5
    kinds = {e['kind'] for e in run.events()}
    assert {'run_submitted', 'job_submitted', 'state_changed', 'details', 'run_finished',
            'started', 'script_exited', 'output_sealed', 'finished'} <= kinds
    sealed = [e for e in run.events('clean') if e['kind'] == 'output_sealed'][0]
    assert sealed['source'] == 'driver' and sealed['data'] == {
        'output': 'rates', 'rows': 10, 'bytes': sealed['data']['bytes']}


def test_run_without_accounting_still_has_details(fake_cluster, tmp_path):
    fake_cluster.accounting = False
    run_pipeline(fake_cluster, tmp_path, run_id='m2')
    run = Run.load('m2')
    run.refresh()
    d = run.job('clean').details()
    assert d.exit_code == 0 and d.usage is None


def test_failed_parent_skipped_and_run_failed(fake_cluster, tmp_path):
    scripts(tmp_path)
    (tmp_path / 'clean.py').write_text("raise SystemExit(1)\n")
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    Manifest(str(path), _submit=False, run_id='m3').open().submit()
    run = Run.load('m3')
    assert run.refresh() == {'clean': 'FAILED', 'report': 'SKIPPED'}
    assert run.status == 'FAILED' and fake_cluster.jobs[101]['state'] == 'CANCELLED'


def test_logs_local(fake_cluster, tmp_path):
    run_pipeline(fake_cluster, tmp_path, run_id='m4')
    run = Run.load('m4')
    run.refresh()
    assert run.job('report').logs() is not None
    assert run.job('report').log_path().endswith('report-101.out')


def test_remote_logs_need_ssh(tmp_path):
    assert isinstance(files_for('hpc', object(), remote=True), NoFiles)
    with pytest.raises(FileAccessError, match='set ssh_files'):
        files_for('hpc', object(), remote=True).read('/x/y.out')


def test_unknown_run():
    with pytest.raises(RunNotFound):
        Run.load('nope')


# ---------- CLI ----------

def test_cli_show_events_logs(fake_cluster, tmp_path, out, capsys):
    run_pipeline(fake_cluster, tmp_path, run_id='c1')
    assert main(['show', 'c1']) == 0
    text = out.getvalue()
    assert 'COMPLETED' in text and 'fake-node' in text and '64 MB' in text and 'timeline' in text
    assert main(['events', 'c1', '--job', 'clean']) == 0
    assert 'output_sealed' in out.getvalue() and 'driver' in out.getvalue()
    assert main(['events', 'latest', '--json']) == 0
    lines = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith('{')]
    assert lines and all('kind' in e for e in lines)
    assert main(['logs', 'c1', 'nope']) == 1
    assert main(['logs', 'c', 'report']) == 0                # unique prefix


def test_cli_runs_lists_store(fake_cluster, tmp_path, out):
    run_pipeline(fake_cluster, tmp_path, run_id='c2')
    Run.load('c2').refresh()
    assert main(['runs']) == 0
    assert 'c2' in out.getvalue() and '2/2' in out.getvalue()


def test_ssh_files(tmp_path, monkeypatch):
    """SshFiles runs `ssh <target> <command>`; a fake ssh runs the command locally."""
    from catena.lib.files import SshFiles
    ssh = tmp_path / 'bin' / 'ssh'
    ssh.parent.mkdir()
    ssh.write_text('#!/bin/bash\necho "$@" >> "$(dirname "$0")/calls"\nbash -c "${@: -1}"\n')
    ssh.chmod(0o755)
    monkeypatch.setenv('PATH', f"{ssh.parent}:/usr/bin:/bin")
    log = tmp_path / 'job.out'
    log.write_text('hello from the cluster\n')
    (tmp_path / 'ev').mkdir()
    (tmp_path / 'ev' / 'a.jsonl').write_text('{}\n')
    f = SshFiles('chris@login')
    assert f.read(str(log)) == 'hello from the cluster\n'
    assert f.read(str(tmp_path / 'missing.out')) is None
    assert f.list(str(tmp_path / 'ev'), '.jsonl') == [str(tmp_path / 'ev' / 'a.jsonl')]
    assert 'BatchMode=yes chris@login' in (ssh.parent / 'calls').read_text()


def test_parse_real_slurm_23_11():
    d = parse_job(json.loads((DATA / 'slurm-23.11-job.json').read_text())['jobs'][0])
    assert d.state == 'COMPLETED' and d.exit_code == 0 and d.name == 'clean'
    assert d.stdout.endswith(f'clean-{d.job_id}.out') and d.submit_time and d.end_time
    a = parse_accounting(json.loads((DATA / 'slurm-23.11-slurmdb-job.json').read_text())['jobs'][0])
    assert a.state == 'COMPLETED' and a.usage.cpu_seconds is not None and a.usage.cpu_seconds > 0



def test_driver_samples_resources(fake_cluster, tmp_path, monkeypatch):
    monkeypatch.setenv('CATENA_SAMPLE_SECONDS', '1')
    run_pipeline(fake_cluster, tmp_path, run_id='rs1')
    run = Run.load('rs1')
    run.refresh()
    samples = run.job('clean').metrics()
    assert samples and {'ts', 'cpu', 'rss_mb', 'procs'} <= set(samples[0])
    assert run.job('clean').allocation()['host']


def test_nodes_from_slurm(fake_cluster):
    from catena.executors import executor_for
    from catena.executors.slurm import parse_node
    real = json.loads((DATA / 'slurm-23.11-nodes.json').read_text())['nodes'][0]
    n = parse_node(real)
    assert (n.name, n.state, n.cpus, n.memory_mb, n.partitions) == ('slurm', 'IDLE', 2, 1536, ['debug'])
    assert n.cpu_load == 0.03 and n.memory_used_mb == 0          # free_mem above real_memory: clamp
    nodes = executor_for(f'test@{fake_cluster.config}').nodes()
    assert nodes[0].cpu_percent == 75 and nodes[0].memory_used_mb == 6144
