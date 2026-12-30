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
