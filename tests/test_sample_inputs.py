# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""C-147: a run on this machine reads a sample of a remote run's outputs."""
import json
import os

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest

from catena import Manifest
from catena.lib.files import FileAccessError, LocalFiles
from catena.lib.sample import fetch_sample
from catena.runs import Run
from catena.store import open_store

from conftest import write_manifest
from test_operations import THREE, three_scripts

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='the local executor needs POSIX')


def sealed_table(folder, files=3, rows=1000):
    """An output as the cluster's Lux root holds it: `files` parquet files, sealed."""
    import lux
    folder.mkdir(parents=True)
    for i in range(files):
        pq.write_table(pa.table({'v': list(range(i * rows, (i + 1) * rows))}),
                       folder / f'part-{i}.parquet')
    lux.seal(folder)
    return folder


@pytest.fixture
def remote_run(tmp_path, monkeypatch, fake_cluster):
    """A run that ran on a cluster: its Lux root is somewhere this machine reads only
    through Run.files (here, a folder; in life, ssh)."""
    three_scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, THREE)
    root = tmp_path / 'cluster-lux'
    sealed_table(root / 'r-remote' / 'clean' / 'rates')
    open_store().add_run({'run_id': 'r-remote', 'manifest': str(path), 'profile': 'hpc',
                          'cluster_profile': 'hpc', 'lux_root': str(root), 'remote': True,
                          'jobs': [{'name': 'clean', 'jobid': 5, 'state': 'COMPLETED',
                                    'outputs': ['rates']}]})
    monkeypatch.setattr(Run, 'files', property(lambda self: LocalFiles()))
    return path


def test_a_local_run_reads_a_sample_of_a_remote_output(remote_run, tmp_path):
    m = Manifest(str(remote_run), _submit=False, run_id='l1', cluster='local',
                 only=['stats'], from_run='r-remote', sample=-1).open()
    m.submit()
    run = Run.load('l1')
    run.wait(poll=0.2)
    assert run.job('stats').state == 'COMPLETED'
    sample = tmp_path / 'lux' / '_samples' / 'r-remote' / 'clean' / 'rates'
    # the job read the sample, not the cluster's path
    assert (tmp_path / 'lux' / 'l1' / 'stats' / 'summary' / 'from.txt').read_text().strip() \
        == str(sample)
    meta = json.loads((sample / '_lux.json').read_text())
    assert meta['sample'] == {'run': 'r-remote', 'files': 3, 'of_files': 3, 'rows_of': 3000,
                              'bytes': meta['sample']['bytes'], 'partial': False}
    assert ds.dataset(str(sample)).count_rows() == 3000
    ev = [e for e in run.events() if e['kind'] == 'sampled']
    assert ev and ev[0]['data']['output'] == 'clean.rates' and ev[0]['data']['files'] == 3
    assert m.reuse['clean']['run'] == 'r-remote'              # still says where it's from


def test_without_sample_the_run_says_how(remote_run):
    open_store().add_run({'run_id': 'r-far', 'manifest': str(remote_run), 'profile': 'hpc',
                          'cluster_profile': 'hpc', 'lux_root': '/cluster/lux', 'remote': True,
                          'jobs': [{'name': 'clean', 'jobid': 6, 'state': 'COMPLETED'}]})
    with pytest.raises(ValueError, match=r'its outputs are on the cluster.*--sample'):
        Manifest(str(remote_run), _submit=False, cluster='local', only=['stats'],
                 from_run='r-far').open()


def test_a_sample_that_cant_be_read_names_the_output(remote_run):
    open_store().add_run({'run_id': 'r-gone', 'manifest': str(remote_run), 'profile': 'hpc',
                          'cluster_profile': 'hpc', 'lux_root': '/cluster/lux', 'remote': True,
                          'jobs': [{'name': 'clean', 'jobid': 7, 'state': 'COMPLETED'}]})
    with pytest.raises(ValueError, match=r"couldn't copy a sample of clean.rates from run r-gone"):
        Manifest(str(remote_run), _submit=False, cluster='local', only=['stats'],
                 from_run='r-gone', sample=8).open()


def test_a_small_budget_takes_the_first_files(tmp_path):
    src = sealed_table(tmp_path / 'src', files=4, rows=50_000)
    one = (src / 'part-0.parquet').stat().st_size
    meta = fetch_sample(LocalFiles(), str(src), tmp_path / 'dest', (one * 2.5) / 2**20, 'r1')
    assert meta['sample']['files'] == 2 and meta['sample']['partial']
    assert meta['rows'] == 100_000 and meta['sample']['rows_of'] == 200_000
    assert sorted(p.name for p in (tmp_path / 'dest').iterdir()) == \
        ['_lux.json', 'part-0.parquet', 'part-1.parquet']
    # a second run uses the copy already there
    again = fetch_sample(LocalFiles(), str(src), tmp_path / 'dest', 0.0001, 'r1')
    assert again == meta


def test_a_blob_is_copied_whole_or_not_at_all(tmp_path):
    import lux
    blob = tmp_path / 'blob'
    blob.mkdir()
    (blob / 'a.bin').write_bytes(b'x' * 300_000)
    (blob / 'b.bin').write_bytes(b'y' * 300_000)
    lux.seal(blob)
    with pytest.raises(FileAccessError, match='copied whole or not at all'):
        fetch_sample(LocalFiles(), str(blob), tmp_path / 'd', 0.4)
    meta = fetch_sample(LocalFiles(), str(blob), tmp_path / 'd', 1)
    assert meta['sample']['files'] == 2 and not meta['sample']['partial']


def test_an_unsealed_output_is_refused(tmp_path):
    (tmp_path / 'half').mkdir()
    with pytest.raises(FileAccessError, match="isn't sealed"):
        fetch_sample(LocalFiles(), str(tmp_path / 'half'), tmp_path / 'd')


def test_the_cli_flag(remote_run, tmp_path, capsys):
    from catena.__main__ import main
    assert main(['run', str(remote_run), '--cluster', 'local', '--only', 'stats',
                 '--from-run', 'r-remote', '--sample', '16', '--wait', '--poll', '0']) == 0
    assert (tmp_path / 'lux' / '_samples' / 'r-remote' / 'clean' / 'rates' / '_lux.json').exists()
