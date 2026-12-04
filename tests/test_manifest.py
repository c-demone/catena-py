# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from catena import Manifest

from conftest import write_manifest


def test_plan_needs_no_cluster(tmp_path):
    path = write_manifest(tmp_path, tmp_path / 'missing-conf.yml', """
jobs:
  - a:
      job_script: a.py
      outputs: {x: {kind: table}}
  - b:
      job_script: b.R
      inputs: {x: a.x}
""")
    dag = Manifest(str(path)).plan()
    assert dag.order() == ['a', 'b']


def test_local_options_override_global_anchor(tmp_path):
    path = write_manifest(tmp_path, tmp_path / 'c.yml', """
job_options:
  - base: &base
      env_modules: [python/3.11]
      cpus_per_task: 2
      partition: short
jobs:
  - a:
      job_script: a.py
      cpus_per_task: 8
      job: *base
""")
    manifest = Manifest(str(path))
    manifest.plan()
    (a,) = manifest.definitions
    assert a.name == 'a'
    assert a.env_modules == ['python/3.11']           # catena option from the anchor
    assert a.job.cpus_per_task == 8                    # local wins
    assert a.job.partition == 'short'                  # inherited sbatch option
    assert a.job.model_dump(exclude_unset=True).get('env_modules') is None  # kept out of sbatch


def test_include_constructor(tmp_path):
    (tmp_path / 'more.yml').write_text("""
jobs:
  - b:
      job_script: b.py
      dependencies: {afterok: a}
""")
    path = write_manifest(tmp_path, tmp_path / 'c.yml', """
jobs:
  - - a:
        job_script: a.py
  - !include more.yml
""")
    dag = Manifest(str(path)).plan()
    assert dag.order() == ['a', 'b']


def test_lux_root_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    path = tmp_path / 'm.yml'
    path.write_text("cluster_profile: x\nlux_root: ~/data\njobs:\n  - a:\n      job_script: a.py\n")
    manifest = Manifest(str(path))
    manifest.plan()
    assert manifest.lux_root == str(tmp_path / 'data')


def test_invalid_manifest_raises_before_submission(tmp_path):
    path = write_manifest(tmp_path, tmp_path / 'c.yml', """
jobs:
  - a:
      job_script: a.py
      dependencies: {afterok: missing}
""")
    with pytest.raises(ValueError, match='unknown job'):
        Manifest(str(path)).plan()
