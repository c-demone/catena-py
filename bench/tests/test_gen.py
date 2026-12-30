# SPDX-License-Identifier: AGPL-3.0-only
import json
import shutil
import subprocess

import pytest

from catena_bench import gen


@pytest.mark.parametrize('shape, jobs, edges', [
    ('chain:50', 50, 49), ('wide:1000', 1000, 0), ('fan:1x200', 201, 200),
    ('fan:3x4', 15, 12), ('layers:10x10', 100, None)])
def test_shapes_have_the_planned_size(shape, jobs, edges):
    dag = gen.build(shape, seed=1)
    assert len(dag.jobs) == jobs
    if edges is not None:
        assert sum(len(p) for p in dag.parents.values()) == edges


def test_every_job_comes_after_its_parents():
    dag = gen.build('layers:10x20', seed=2)
    seen = set()
    for j in dag.jobs:
        assert set(dag.parents[j]) <= seen
        seen.add(j)
    # layers: every job below the first has one or two parents, all in the layer above
    assert all(1 <= len(dag.parents[j]) <= 2 for j in dag.jobs[20:])


def test_the_same_seed_gives_the_same_graph():
    assert gen.build('layers:10x10', 1).parents == gen.build('layers:10x10', 1).parents
    assert gen.build('layers:10x10', 1).parents != gen.build('layers:10x10', 2).parents


def test_bad_shapes_say_what_is_allowed():
    for bad in ('ring:5', 'chain:x', 'layers:3', 'wide:0'):
        with pytest.raises(ValueError, match='shape'):
            gen.build(bad, 0)


def test_every_format_is_written(tmp_path):
    [folder] = gen.gen_dags(['layers:3x4'], 5, tmp_path, job='sleep 1')
    assert folder.name == 'layers-3x4'
    for f in ('dag.json', 'job.sh', 'catena.yml', 'submit.sh', 'Snakefile', 'main.nf',
              'nextflow.config'):
        assert (folder / f).exists(), f
    info = json.loads((folder / 'dag.json').read_text())
    assert info['jobs'] == 12 and info['seed'] == 5
    assert 'sleep 1' in (folder / 'job.sh').read_text()
    # the sbatch loop makes one sbatch call per job
    assert (folder / 'submit.sh').read_text().count('$(sbatch ') == 12


def test_the_manifest_is_one_catena_accepts(tmp_path):
    pytest.importorskip('catena')
    from catena.jobs import Manifest
    [folder] = gen.gen_dags(['layers:3x4'], 5, tmp_path, formats=['catena'])
    stamped = gen.stamp(folder, tmp_path / 'cbdeadbeef', 'cbdeadbeef')
    dag = Manifest(str(stamped / 'catena.yml'), _submit=False).plan()
    assert len(dag) == 12


def test_stamp_gives_each_run_its_own_names(tmp_path):
    [folder] = gen.gen_dags(['chain:3'], 0, tmp_path / 'src')
    run = gen.stamp(folder, tmp_path / 'cb0001', 'cb0001')
    text = (run / 'catena.yml').read_text()
    assert 'CBTOKEN' not in text and 'cb0001_j00002' in text
    assert (run / 'submit.sh').stat().st_mode & 0o111


@pytest.mark.skipif(shutil.which('snakemake') is None, reason='snakemake is not installed')
def test_the_snakefile_is_one_snakemake_accepts(tmp_path):
    [folder] = gen.gen_dags(['layers:3x4'], 5, tmp_path, formats=['snakemake'])
    run = gen.stamp(folder, tmp_path / 'cbabc', 'cbabc')
    p = subprocess.run(['snakemake', '-s', 'Snakefile', '-n', '--quiet', 'rules'], cwd=run,
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_arrays_are_seeded_and_fail_the_planned_share(tmp_path):
    a = gen.gen_arrays([100], 5, tmp_path / 'a', kinds=['count', 'sweep'], fail='3%',
                       sleep='1-30')
    b = gen.gen_arrays([100], 5, tmp_path / 'b', kinds=['count'], fail='3%', sleep='1-30')
    assert [f.name for f in a] == ['count-100', 'sweep-100']
    assert (a[0] / 'tasks.tsv').read_text() == (b[0] / 'tasks.tsv').read_text()
    rows = [line.split('\t') for line in (a[0] / 'tasks.tsv').read_text().splitlines()]
    assert len(rows) == 100 and sum(int(r[2]) for r in rows) == 3
    assert all(1 <= float(r[1]) <= 30 for r in rows)
    info = json.loads((a[0] / 'dag.json').read_text())
    assert info['jobs'] == 100 and len(info['failing']) == 3
    assert '--array=0-99 ' in (a[0] / 'submit.sh').read_text()
    assert 'x: [0, 1, 2' in (a[1] / 'catena.yml').read_text()


def test_an_array_task_runs_its_own_seconds_and_fails_on_purpose(tmp_path):
    [folder] = gen.gen_arrays([4], 1, tmp_path / 'src', fail='50%', sleep='0-0')
    run = gen.stamp(folder, tmp_path / 'cbx', 'cbx')
    assert 'CBWORKDIR' not in (run / 'job.sh').read_text()
    failing = json.loads((run / 'dag.json').read_text())['failing']
    for i in range(4):
        p = subprocess.run(['bash', str(run / 'job.sh'), str(i)], capture_output=True, text=True)
        assert (p.returncode == 1) == (i in failing), (i, p.stderr)


def test_the_array_manifest_is_one_catena_accepts(tmp_path):
    pytest.importorskip('catena')
    from catena.jobs import Manifest
    for f in gen.gen_arrays([10], 5, tmp_path, kinds=['count', 'sweep'], parallel=4):
        stamped = gen.stamp(f, tmp_path / f'cb{f.name}'.replace('-', ''), 'cbarr')
        dag = Manifest(str(stamped / 'catena.yml'), _submit=False).plan()
        assert len(dag) == 1
