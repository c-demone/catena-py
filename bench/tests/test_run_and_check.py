# SPDX-License-Identifier: AGPL-3.0-only
"""A whole run, start to finish, against the fake tools and the fake Slurm in conftest."""
import json
from pathlib import Path

import pytest

from catena_bench import check, cli, env, runner, spec

HERE = Path(__file__).resolve().parent


def open_run(lab_dir):
    lab = spec.load_lab('change', lab_dir)
    exp = spec.load_experiment('E1', 'change', lab_dir)
    return lab, exp, env.open_run(exp, 'change', lab)


def make_runner(lab_dir, fake_slurm, out, **kw):
    lab = spec.load_lab('change', lab_dir)
    exp = spec.load_experiment('E1', 'change', lab_dir)
    sets = {'bench_tests': str(HERE), 'ledger': str(fake_slurm), **kw.pop('sets', {})}
    return runner.Runner(exp, lab, spec.load_tools(lab_dir), out, sets=sets,
                         echo=lambda s: None, **kw)


def samples(out):
    return [json.loads(line) for line in (out / runner.SAMPLES).read_text().splitlines()]


def test_env_writes_a_complete_manifest(lab_dir):
    lab, exp, out = open_run(lab_dir)
    assert out.parent.name == 'E1' and out.name.endswith('_change')
    m = json.loads((out / 'manifest.json').read_text())
    assert m['experiment'] == 'E1' and m['seed'] == 7 and m['tier'] == 'change'
    assert set(m['cluster']) >= {'slurm', 'api_versions', 'nodes', 'settings', 'accounting'}
    assert m['baselines']['fast'] == 'fast 1.0'
    # a second run on the same day gets its own folder
    assert env.open_run(exp, 'change', lab) != out


def test_a_run_measures_every_tool_in_turn(lab_dir, fake_slurm):
    _, _, out = open_run(lab_dir)
    r = make_runner(lab_dir, fake_slurm, out)
    r.prepare()
    assert r.run(['submit']) == 0
    rows = samples(out)
    accepted = [x for x in rows if x.get('metric') == 'accepted_s' and not x['warmup']]
    # 2 shapes × 2 runnable tools × 3 reps
    assert len(accepted) == 12
    # interleaved: slow, fast, slow, fast … within each shape
    order = [x['tool'] for x in accepted if x['setting'] == {'shape': 'chain:4'}]
    assert order == ['slow', 'fast'] * 3
    # warm-ups are written but marked
    assert any(x.get('warmup') for x in rows if x.get('metric') == 'accepted_s')
    # missing and planned tools are written down, with the reason
    skips = {x['tool']: x['skip'] for x in rows if 'skip' in x}
    assert 'not on PATH' in skips['missing'] and 'C-999' in skips['future']
    # every job of every run was seen once
    assert all(x['value'] == 0 for x in rows if x.get('metric') == 'duplicates')
    m = json.loads((out / 'manifest.json').read_text())
    assert m['steps']['submit']['reps'] == 3


def test_a_tool_that_stops_half_way_is_a_failed_run(lab_dir, fake_slurm, monkeypatch):
    _, _, out = open_run(lab_dir)
    r = make_runner(lab_dir, fake_slurm, out)
    r.prepare()
    step = r.exp.step('submit')
    step.tools = ['broken']
    monkeypatch.setattr(step, 'timeout', 20)
    assert r.run(['submit'], reps=1) == 1
    failed = [x for x in samples(out) if 'failed' in x and not x['warmup']]
    assert failed and '2 of' in failed[0]['failed']
    assert list((out / 'logs' / 'submit').glob('broken-*.log'))


def test_wall_time_steps_and_tier_only_steps(lab_dir, fake_slurm):
    _, _, out = open_run(lab_dir)
    r = make_runner(lab_dir, fake_slurm, out)
    r.run(['nap', 'elsewhere'])
    rows = samples(out)
    walls = [x['value'] for x in rows if x.get('metric') == 'wall_s']
    assert len(walls) == 2 and all(w >= 0.05 for w in walls)
    assert any(x.get('skip', '').startswith('runs in the nightly') for x in rows)


def test_a_matrix_key_given_on_the_command_line_runs_one_value(lab_dir, fake_slurm):
    _, _, out = open_run(lab_dir)
    r = make_runner(lab_dir, fake_slurm, out, sets={'shape': 'wide:6'})
    r.prepare()
    r.run(['submit'], tools=['fast'], reps=1)
    shapes = {x['setting']['shape'] for x in samples(out) if x.get('metric') == 'accepted_s'}
    assert shapes == {'wide:6'}


def test_dry_run_runs_nothing(lab_dir, fake_slurm):
    _, _, out = open_run(lab_dir)
    printed = []
    r = make_runner(lab_dir, fake_slurm, out, dry_run=True)
    r.echo = printed.append
    r.run(['submit'])
    assert not (out / runner.SAMPLES).exists() or not (out / runner.SAMPLES).read_text().count('metric')
    assert any('fake_tool.py' in line for line in printed)


def test_check_judges_every_kind_of_rule(lab_dir, fake_slurm):
    _, exp, out = open_run(lab_dir)
    r = make_runner(lab_dir, fake_slurm, out)
    r.prepare()
    r.run(['submit'])
    verdicts, md = check.write(exp, out)
    by_id = {v.id: v for v in verdicts}
    # fast takes no time per job and slow 20 ms: fast is far within 25% of slow
    assert by_id['E1.1'].verdict == 'pass'
    assert by_id['E1.2'].verdict == 'pass'
    assert by_id['E1.3'].verdict == 'waiting'
    assert by_id['E1.4'].verdict == 'no-data' and 'nightly' in by_id['E1.4'].reason
    text = (out / 'summary.md').read_text()
    assert '| E1.1 fast within 25% of slow' in text and 'C-999' in text
    assert json.loads((out / 'summary.json').read_text())['verdicts']


def test_ratio_verdicts_need_the_whole_interval(tmp_path):
    exp = spec.Experiment('E9', 't', ['change'], 0, [spec.Step('s', 's', ['a', 'b'])])
    out = tmp_path / 'run'
    out.mkdir()
    (out / 'manifest.json').write_text('{"tier": "change"}')

    def judge(a, b, bar=1.25):
        lines = [json.dumps({'step': 's', 'tool': t, 'metric': 'm', 'value': v, 'setting': {}})
                 for t, vals in (('a', a), ('b', b)) for v in vals]
        (out / runner.SAMPLES).write_text('\n'.join(lines))
        rule = {'id': 'R', 'text': 'r', 'kind': 'ratio', 'step': 's', 'metric': 'm',
                'subject': 'a', 'against': 'b', 'bar': bar}
        return check.judge(rule, check.Samples(out), exp, 'change').verdict

    assert judge([1.0, 1.01, 0.99], [1.0, 1.0, 1.0]) == 'pass'
    assert judge([3.0, 3.1, 2.9], [1.0, 1.0, 1.0]) == 'fail'
    assert judge([0.5, 2.0, 1.3], [1.0, 1.0, 1.0]) == 'inconclusive'


def test_cli_names_commands_that_come_later(capsys):
    assert cli.main(['cloud', 'up', 'aks']) == 2
    assert 'spend' in capsys.readouterr().err
    with pytest.raises(SystemExit, match='--out'):                 # gen lux is real now (E3)
        cli.main(['gen', 'lux', '--seed', '3'])


def test_cli_passes_unknown_options_to_the_step():
    assert cli.split_extra(['--shape', 'wide:1000', '--minutes=10', '--webhook']) == \
        {'shape': 'wide:1000', 'minutes': '10', 'webhook': 'true'}
    with pytest.raises(SystemExit):
        cli.split_extra(['stray'])


def test_cli_end_to_end(lab_dir, fake_slurm, tmp_path, capsys):
    assert cli.main(['--experiments', str(lab_dir), 'env', '--exp', 'E1']) == 0
    out = capsys.readouterr().out.strip()
    args = ['--experiments', str(lab_dir), 'run', 'E1', '--out', out, '--prepare',
            '--step', 'submit', '--tools', 'fast,slow', '--reps', '2',
            '--bench-tests', str(HERE), '--ledger', str(fake_slurm)]
    assert cli.main(args) == 0
    assert cli.main(['--experiments', str(lab_dir), 'check', 'E1', out]) == 0
    assert '**pass**' in capsys.readouterr().out
    pytest.importorskip('pyarrow')
    assert cli.main(['--experiments', str(lab_dir), 'collect', out]) == 0
    import pyarrow.parquet as pq
    t = pq.read_table(Path(out) / 'samples.parquet')
    assert t.num_rows > 0 and 'value' in t.column_names


def test_one_run_at_a_time(lab_dir, fake_slurm, tmp_path, monkeypatch):
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    held = runner.take_lock()
    try:
        with pytest.raises(spec.SpecError, match='another catena-bench run'):
            runner.take_lock()
    finally:
        held.close()
    runner.take_lock().close()


def test_a_watch_step_counts_requests_in_the_window(lab_dir, fake_slurm, monkeypatch):
    """A watch step waits for every job, then reads the counters around the window."""
    from catena_bench import slurm
    readings = iter([{'rpc_by_type': {'REQUEST_JOB_INFO': 10, 'REQUEST_STATS_INFO': 3},
                      'rpc_by_user': {}},
                     {'rpc_by_type': {'REQUEST_JOB_INFO': 70, 'REQUEST_STATS_INFO': 9},
                      'rpc_by_user': {}}])
    monkeypatch.setattr(slurm, 'sdiag', lambda: next(readings))
    monkeypatch.setattr(runner.time, 'sleep', lambda s: None)   # no real minutes
    step = spec.Step('watch', 'w', ['fast'], measure='watch', timeout=30)
    work = lab_dir.parent / 'w'
    from catena_bench import gen
    [folder] = gen.gen_dags(['wide:3'], 0, lab_dir.parent / 'd')
    gen.stamp(folder, work, 'cbw')
    values = {'work': str(work), 'jobs': 3, 'minutes': 1, 'settle': 0}
    cmd = f'python3 {HERE}/fake_tool.py {work} {fake_slurm} 0'
    res = runner.run_watch(cmd, step, values, lab_dir.parent / 'w.log', dict(__import__('os').environ))
    assert res.ok, res.note
    # 60 requests (the sdiag ones left out) over a window of ~0 real minutes is huge;
    # what matters here is that the window was read and STATS_INFO dropped
    assert res.metrics['rpc_per_min'] > 0 and 'REQUEST_JOB_INFO' in res.note
    assert 'STATS_INFO' not in res.note


def test_a_complete_step_measures_submission_and_makespan(lab_dir, monkeypatch, tmp_path):
    """run_complete waits for every task, then reads makespan from the tasks' times."""
    from catena_bench import slurm
    t0 = __import__('time').time()
    done = [{'id': f'7_{i}', 'name': 'cbx_arr', 'state': 'FAILED' if i == 2 else 'COMPLETED',
             'submit': t0, 'start': t0 + i, 'end': t0 + i + 10} for i in range(4)]
    monkeypatch.setattr(slurm, 'tasks_since', lambda start, who=None: done)
    monkeypatch.setattr(slurm, 'queue_size', lambda who=None: 0)
    monkeypatch.setattr(slurm, 'wait_empty', lambda who=None, timeout=0: True)
    monkeypatch.setattr(slurm, 'cancel', lambda ids: None)
    monkeypatch.setattr(runner, '_next_second', lambda: None)
    monkeypatch.setattr(runner.time, 'sleep', lambda s: None)
    step = spec.Step('run', 'r', ['x'], measure='complete', timeout=30)
    res = runner.run_complete('true', step, {'jobs': 4, 'work': str(tmp_path)},
                              tmp_path / 'r.log', dict(__import__('os').environ))
    assert res.ok, res.note
    assert res.metrics['makespan_s'] == 13 and res.metrics['failed'] == 1
    assert res.metrics['tasks_seen'] == 4 and 'accepted_s' in res.metrics
