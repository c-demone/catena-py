# SPDX-License-Identifier: AGPL-3.0-only
"""E4's harness: the generated pipeline, the retry counts and the snapshot shapes."""
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from catena_bench import gen, reuse
from catena_bench.spec import expand

HERE = Path(__file__).resolve().parent


def stamped(tmp_path, shape='layers:3x3', seed=4):
    src = reuse.gen_pipelines([shape], seed, tmp_path / 'gen')[0]
    work = tmp_path / 'work' / 'cbtest'
    gen.stamp(src, work, 'cbtest')
    return work, json.loads((work / 'dag.json').read_text())


def test_job_script_writes_what_the_harness_expects(tmp_path):
    work, info = stamped(tmp_path)
    (work / 'phase').write_text('first')
    for j in info['order']:
        ins = [str(work / 'out' / f'{p}.txt') for p in info['parents'][j]]
        subprocess.run(['bash', str(work / 'job-e4.sh'), j, str(work / 'out' / f'{j}.txt'),
                        *ins], check=True)
    want = reuse.expected(info['parents'], info['order'])
    assert all((work / 'out' / f'{j}.txt').read_bytes() == want[j] for j in info['order'])
    assert sorted(reuse.started(work, 'first')) == sorted(info['order'])


def test_job_script_reads_lux_inputs_as_catena_passes_them(tmp_path):
    # catena gives the job its name in LUX_TASK and its inputs as LUX_IN_P0, LUX_IN_P1
    work, info = stamped(tmp_path)
    (work / 'phase').write_text('first')
    lux = tmp_path / 'lux' / 'run'
    for j in info['order']:
        env = {**os.environ, 'LUX_TASK': j, 'LUX_OUT_DATA': str(lux / j / 'data')}
        for k, p in enumerate(info['parents'][j]):
            env[f'LUX_IN_P{k}'] = str(lux / p / 'data')
        subprocess.run(['bash', str(work / 'job-e4.sh')], env=env, check=True)
    want = reuse.expected(info['parents'], info['order'])
    assert all((lux / j / 'data' / 'out.txt').read_bytes() == want[j] for j in info['order'])


def test_catena_manifest_passes_parents_as_inputs(tmp_path):
    work, info = stamped(tmp_path)
    text = (work / 'catena.yml').read_text()
    child = next(j for j in info['order'] if len(info['parents'][j]) == 2)
    a, b = info['parents'][child]
    assert f'inputs: {{p0: {a}.data, p1: {b}.data}}' in text
    assert 'outputs: {data: {kind: blob}}' in text
    # what the harness writes next to the pipeline stays out of the snapshot
    assert 'ran/' in (work / '.gitignore').read_text()


def test_pick_chooses_a_job_in_the_middle():
    parents = {'a': [], 'b': ['a'], 'c': ['b']}
    assert reuse.pick(parents, ['a', 'b', 'c'], random.Random(1)) == 'b'
    assert reuse.descendants(parents, 'a') == {'b', 'c'}


def retry(tmp_path, first='first', again='retry'):
    work, info = stamped(tmp_path)
    tool = f'{sys.executable} {HERE}/fake_reuse_tool.py {{work}}'
    spec = {'first': f'{tool} {first}', 'retry': f'{tool} {again}', 'outputs': 'files'}
    values = {'work': str(work), 'token': 'cbtest'}
    return reuse.run_retry(spec, values, expand, tmp_path / 'log', dict(os.environ),
                           random.Random(3), timeout=60)


def test_a_good_retry_counts_nothing(tmp_path):
    m = retry(tmp_path)
    assert m['first_exit'] == 1 and m['retry_exit'] == 0
    assert (m['unneeded_reruns'], m['missed_reruns'], m['changed_outputs'],
            m['wrong_outputs']) == (0, 0, 0, 0), m.get('note')
    assert m['retry_ran'] >= 1


def test_a_retry_that_runs_everything_again_is_caught(tmp_path):
    m = retry(tmp_path, again='rerun')
    assert m['unneeded_reruns'] > 0
    assert m['wrong_outputs'] == 0         # the same bytes, but work that wasn't needed


def test_a_retry_that_changes_a_reused_output_is_caught(tmp_path):
    m = retry(tmp_path, again='clobber')
    assert m['changed_outputs'] == 1
    assert m['wrong_outputs'] >= 1


def test_repos_are_the_same_bytes_every_time(tmp_path):
    a = reuse.gen_repos(tmp_path / 'a', 4, ['small'])['small']
    b = reuse.gen_repos(tmp_path / 'b', 4, ['small'])['small']
    files = sorted(p.relative_to(a) for p in a.rglob('*') if p.is_file() and '.git' not in p.parts)
    assert len([f for f in files if f.suffix == '.py']) == 11
    assert all((a / f).read_bytes() == (b / f).read_bytes() for f in files)


def test_compare_hashes(tmp_path):
    for name, h in (('a', 'abc'), ('b', 'abc'), ('c', 'def')):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'hashes.json').write_text(json.dumps(
            {'machine': name, 'os': 'X', 'hashes': {'small': h}}))
    assert reuse.compare_hashes(tmp_path / 'a', tmp_path / 'b')[1].endswith('equal')
    assert reuse.compare_hashes(tmp_path / 'a', tmp_path / 'c')[1].endswith('DIFFERENT')


def test_snap_refuses_over_the_limit_and_names_the_file(tmp_path):
    pytest.importorskip('catena.lib.snapshot')
    (tmp_path / 'code.py').write_text('print(1)\n')
    (tmp_path / 'big.csv').write_bytes(b'0' * 3_000_000)
    r = reuse.snap(str(tmp_path), max_mb=2)
    assert 'big.csv' in r['refused']
    (tmp_path / 'big.csv').unlink()
    r = reuse.snap(str(tmp_path), max_mb=2)
    assert r['files'] == 1 and len(r['hash']) == 16
