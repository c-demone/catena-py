# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.8: Lux backends: lux_backend on a cluster profile picks Lux Local or Lux Fabric."""
import pytest
from pydantic import ValidationError

from catena.jobs import Manifest
from catena.lib import lux
from catena.lib.lux_backends import FabricBackend, LocalBackend, backend_for
from catena.models.config import SlurmCluster

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts


def test_backend_for_names():
    assert isinstance(backend_for(None), LocalBackend)
    assert isinstance(backend_for('local'), LocalBackend)
    assert isinstance(backend_for('Fabric'), FabricBackend)
    with pytest.raises(ValueError, match="lux_backend must be one of local, fabric"):
        backend_for('s3')


def test_profile_setting_is_checked():
    assert SlurmCluster(api_host='h').lux_backend == 'local'
    assert SlurmCluster(api_host='h', lux_backend='fabric').lux_backend == 'fabric'
    with pytest.raises(ValidationError, match="lux_backend must be one of"):
        SlurmCluster(api_host='h', lux_backend='nfs')


def test_the_driver_seals_with_the_backend():
    outputs = {'rates': {'kind': 'table'}}
    local = lux.wrap_script('#!/bin/sh\ntrue\n', 'clean', outputs)
    assert 'python3 -m lux seal "$1"' in local                      # default: Lux Local
    fabric = lux.wrap_script('#!/bin/sh\ntrue\n', 'clean', outputs,
                             seal_shell=FabricBackend().seal_shell())
    assert 'luxdf seal "$1"' in fabric and 'python3 -m lux' not in fabric


def _config(fake_cluster, backend):
    text = fake_cluster.config.read_text()
    fake_cluster.config.write_text(text + f"    lux_backend: {backend}\n")


def test_a_fabric_profile_is_refused_while_fabric_is_not_supported(fake_cluster, tmp_path):
    scripts(tmp_path)
    _config(fake_cluster, 'fabric')
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    with pytest.raises(RuntimeError, match="Lux Fabric isn't supported by this catena yet"):
        Manifest(str(path), _submit=False).open()
    assert fake_cluster.requests == []                              # nothing was submitted


def test_a_local_profile_runs_as_before(fake_cluster, tmp_path):
    scripts(tmp_path)
    _config(fake_cluster, 'local')
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='b1')
    m.open()
    assert m.lux_backend.name == 'local'
    m.submit()
    assert {b['job']['name'] for b in fake_cluster.requests} == {'clean', 'report'}
    assert 'python3 -m lux seal' in fake_cluster.requests[0]['job']['script']
