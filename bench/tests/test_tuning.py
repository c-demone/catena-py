# SPDX-License-Identifier: AGPL-3.0-only
"""E10's harness: the history generator, the answer key, scoring, the replay."""
import json

import pytest

pytest.importorskip('catena.insights')

from catena_bench import cli, tuning  # noqa: E402


@pytest.fixture
def history(tmp_path):
    tuning.gen_history(tmp_path / 'h', 10, 4, 30)
    return tmp_path / 'h'


def test_the_history_is_the_same_for_a_seed(tmp_path, history):
    tuning.gen_history(tmp_path / 'again', 10, 4, 30)
    assert (history / 'history.jsonl').read_text() == \
        (tmp_path / 'again' / 'history.jsonl').read_text()
    rows = (history / 'history.jsonl').read_text().splitlines()
    truth = json.loads((history / 'truth.json').read_text())
    jobs = sum(len(p['jobs']) for p in truth['pipelines'].values())
    assert len(rows) == jobs * 30
    key = tuning.read_key(history / 'answer-key.csv')
    assert len(key) == jobs


def test_the_key_follows_the_true_distribution():
    j = {'peak_mb': 1000, 'sigma_memory': 0.0, 'elapsed_s': 600, 'sigma_time': 0.0,
         'cpus': 8, 'busy': 0.2, 'ask_memory_mb': 8000, 'ask_time_minutes': 120}
    k = tuning.key_for(j)
    assert k['memory_mb'] == 1280 and k['time_minutes'] == 13
    assert k['cpus'] == 2                                    # 1.6 busy of 8, kept 90% busy


def test_recommend_scores_insights_against_the_key(tmp_path, history):
    r = tuning.recommend(history, 0, tmp_path / 'w')
    assert r['values'] >= 6 and r['misses'] == 0
    assert {'job', 'kind', 'insights', 'key', 'kept', 'miss'} <= set(r['scored'][0])


def test_a_wrong_key_shows_up_as_misses(tmp_path, history):
    r = tuning.recommend(history, 0, tmp_path / 'w')
    key = tmp_path / 'wrong.csv'
    rows = ['pipeline,job,memory_mb,time_minutes,cpus']
    for (p, job), v in tuning.read_key(history / 'answer-key.csv').items():
        rows.append(f"{p},{job},{v['memory_mb'] * 2},{v['time_minutes']},{v['cpus']}")
    key.write_text('\n'.join(rows) + '\n')
    run = tmp_path / 'run'
    (run / 'recommend').mkdir(parents=True)
    (run / 'recommend' / f"{r['pipeline']}.json").write_text(json.dumps(r['scored']))
    (run / 'samples.jsonl').write_text(json.dumps(
        {'step': 'recommend', 'tool': 'catena', 'rep': 0, 'metric': 'misses',
         'value': 0, 'setting': {}}) + '\n')
    jobs = len({s['job'] for s in r['scored']})
    assert tuning.rescore(run, key) == jobs                  # every memory value is off
    row = json.loads((run / 'samples.jsonl').read_text())
    assert row['value'] == jobs and (run / 'samples.jsonl.before-key').exists()


def test_auto_saves_memory_without_failures(tmp_path, history):
    off = tuning.replay(history, 1, 'off', tmp_path / 'w', runs=20, warm=10)
    auto = tuning.replay(history, 1, 'auto', tmp_path / 'w', runs=20, warm=10)
    # (under-askers get more memory, and stop failing, so the total can go up)
    assert auto['over_mem_ratio'] < 0.7 and off['over_mem_ratio'] == 1
    assert auto['failures'] <= off['failures']
    assert auto['failures_after_tuning'] == 0 and auto['below_peak'] == 0
    assert off['tuned_jobs'] == 0 and auto['tuned_jobs'] > 0


def test_a_jump_fails_once_then_tuning_pauses(tmp_path, history):
    m = tuning.replay(history, 0, 'auto', tmp_path / 'w', runs=15, warm=10, jump_at=5)
    if m['failures']:                     # the margin may hold; if not, catena must react
        assert m['restored'] == m['failures_after_tuning'] and m['paused'] >= 1
        assert m['unhandled'] == 0 and m['recovered_next'] >= 1


def test_load_history_and_seff_report(tmp_path, history, capsys):
    assert cli.main(['load-history', str(history), '--store', str(tmp_path / 's.db')]) == 0
    from catena.store import RunStore
    assert len(RunStore(tmp_path / 's.db').pipelines()) == 4
    assert cli.main(['seff-report', str(history), '--pipelines', '1']) == 0
    out = capsys.readouterr().out
    assert '== e10-p00' in out and 'efficiency median' in out


def test_gen_history_from_the_cli(tmp_path, capsys):
    assert cli.main(['gen', 'history', '--seed', '10', '--pipelines', '2', '--runs', '5',
                     '--out', str(tmp_path / 'g')]) == 0
    assert (tmp_path / 'g' / 'answer-key.csv').exists()
    assert 'over-ask' in capsys.readouterr().err
