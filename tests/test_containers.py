# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.7.1: jobs that run in a container with Apptainer."""
import shutil

import pytest

from catena import Manifest
from catena.lib.lux import wrap_script
from catena.models.job_manifest import ContainerSpec
from catena.runs import Run

from conftest import write_manifest

# stands in for apptainer: records its arguments, then runs the script itself
FAKE_APPTAINER = """#!/bin/bash
echo "$@" > "{log}"
shift                                    # exec
while [ $# -gt 0 ]; do
    case "$1" in
        --bind|-B) shift 2 ;;
        --*) shift ;;
        *) break ;;
    esac
done
image="$1"; shift
echo "in $image" >&2
exec "$@"
"""

JOB = """
jobs:
  - train:
      job_script: train.sh
      container:
        image: docker://python:3.12-slim
        bind: [/scratch, '/data:/data:ro']
        gpu: true
      outputs: {model: {kind: blob}}
"""


def fake_apptainer(tmp_path, name='apptainer'):
    log = tmp_path / 'apptainer-args'
    path = tmp_path / 'bin' / name
    path.write_text(FAKE_APPTAINER.format(log=log))
    path.chmod(0o755)
    return log


def test_container_options():
    assert ContainerSpec(image='x.sif').gpu is False
    with pytest.raises(Exception):
        ContainerSpec(image='x.sif', mounts=['/a'])


def test_a_job_runs_in_its_image(fake_cluster, tmp_path):
    log = fake_apptainer(tmp_path)
    (tmp_path / 'train.sh').write_text('#!/bin/bash\nmkdir -p "$LUX_OUT_MODEL"\n'
                                       'echo weights > "$LUX_OUT_MODEL/model.bin"\n')
    path = write_manifest(tmp_path, fake_cluster.config, JOB)
    m = Manifest(str(path), _submit=False, run_id='k1').open()
    m.submit()
    run = Run.load('k1')
    run.refresh()
    assert run.job('train').state == 'COMPLETED', run.job('train').logs('err')
    args = log.read_text().split()
    lux_root = str(tmp_path / 'lux')
    assert args[:2] == ['exec', '--nv']
    assert ['--bind', lux_root] == args[args.index(lux_root) - 1:args.index(lux_root) + 1]
    assert '/scratch' in args and '/data:/data:ro' in args
    assert args[-2] == 'docker://python:3.12-slim'
    assert 'in docker://python:3.12-slim' in run.job('train').logs('err')
    assert (tmp_path / 'lux' / 'k1' / 'train' / 'model' / '_lux.json').is_file()
    kinds = [e['kind'] for e in run.events('train') if e['source'] == 'driver']
    assert 'container' in kinds


def test_singularity_works_too(fake_cluster, tmp_path):
    log = fake_apptainer(tmp_path, 'singularity')
    (tmp_path / 'train.sh').write_text('#!/bin/bash\nmkdir -p "$LUX_OUT_MODEL"; touch "$LUX_OUT_MODEL/m"\n')
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - train:\n      job_script: train.sh\n"
                          "      container: /images/torch.sif\n"
                          "      outputs: {model: {kind: blob}}\n")
    m = Manifest(str(path), _submit=False, run_id='k2').open()
    m.submit()
    run = Run.load('k2')
    run.refresh()
    assert run.job('train').state == 'COMPLETED'
    assert log.read_text().split()[-2] == '/images/torch.sif'


@pytest.mark.skipif(bool(shutil.which('apptainer') or shutil.which('singularity')),
                    reason='this machine has apptainer')
def test_no_apptainer_fails_clearly(fake_cluster, tmp_path):
    (tmp_path / 'train.sh').write_text('#!/bin/bash\ntrue\n')
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - train:\n      job_script: train.sh\n"
                          "      container: docker://alpine\n")
    m = Manifest(str(path), _submit=False, run_id='k3').open()
    m.submit()
    run = Run.load('k3')
    run.refresh()
    assert run.job('train').state == 'FAILED'
    assert fake_cluster.jobs[100]['returncode'] == 5
    assert 'apptainer (or singularity) is not on PATH' in run.job('train').logs('err')


def test_container_with_timeout_and_retries():
    w = wrap_script('#!/bin/bash\ntrue\n', 't', None, timeout=60, retries=1,
                    container=ContainerSpec(image='x.sif', options=['--cleanenv']))
    assert 'exec --cleanenv' in w
    assert w.index('catena_cmd+=(x.sif "$task_script")') < \
        w.index('catena_cmd=(timeout --kill-after=30 60 "${catena_cmd[@]}")')
