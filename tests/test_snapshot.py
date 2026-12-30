# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Code snapshots: what's kept, the limit, where they're stored, remote drivers, gc."""
import os
import subprocess
from pathlib import Path

import pytest

from catena import Manifest
from catena.__main__ import main
from catena.lib import snapshot
from catena.store import open_store

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts
from test_remote import remote_cluster, remote_manifest  # noqa: F401 (fixture)


def project(tmp_path):
    (tmp_path / 'src').mkdir(parents=True)
    (tmp_path / 'src' / 'model.py').write_text('print(1)\n')
    (tmp_path / 'run.sh').write_text('#!/bin/bash\necho hi\n')
    (tmp_path / 'run.sh').chmod(0o755)
    (tmp_path / '.git').mkdir()
    (tmp_path / '.git' / 'HEAD').write_text('ref: x\n')
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data' / 'big.parquet').write_bytes(b'x' * 1000)
    (tmp_path / 'notes.tmp').write_text('scratch')
    (tmp_path / '.gitignore').write_text('# data stays out\ndata/\n*.tmp\n')
    return tmp_path


def test_collect_leaves_out_git_and_ignored_files(tmp_path):
    snap = snapshot.collect(project(tmp_path))
    paths = [f['path'] for f in snap.files]
    assert paths == ['.gitignore', 'run.sh', 'src/model.py']
    assert len(snap.hash) == 16


def test_same_code_same_hash_and_bytes(tmp_path):
    a = snapshot.collect(project(tmp_path))
    os.utime(tmp_path / 'run.sh', (1, 1))           # times don't matter
    b = snapshot.collect(tmp_path)
    assert (a.hash, a.archive) == (b.hash, b.archive)
    (tmp_path / 'src' / 'model.py').write_text('print(2)\n')
    assert snapshot.collect(tmp_path).hash != a.hash


def test_exclude_patterns(tmp_path):
    snap = snapshot.collect(project(tmp_path), exclude=['src/'])
    assert [f['path'] for f in snap.files] == ['.gitignore', 'run.sh']


def test_over_the_limit_names_the_biggest_files(tmp_path):
    project(tmp_path)
    (tmp_path / 'weights.bin').write_bytes(b'0' * 300_000)
    with pytest.raises(snapshot.SnapshotTooBig, match=r'weights\.bin \(293\.0 KB\).*snapshot\.max_mb'):
        snapshot.collect(tmp_path, max_mb=0.1)


def test_over_the_limit_names_only_the_files_that_matter(tmp_path):
    # E4: a 30 MB file left in a project of small files is named alone, not followed
    # by four of the small files at "0.0 MB"
    project(tmp_path)
    (tmp_path / 'big.csv').write_bytes(b'0' * 3_000_000)
    with pytest.raises(snapshot.SnapshotTooBig) as e:
        snapshot.collect(tmp_path, max_mb=2)
    assert 'Biggest files: big.csv (2.9 MB). ' in str(e.value)


def test_limit_from_manifest_then_environment(monkeypatch):
    monkeypatch.delenv('CATENA_SNAPSHOT_MAX_MB', raising=False)
    assert snapshot.settings(None) == (True, 50.0, [])
    monkeypatch.setenv('CATENA_SNAPSHOT_MAX_MB', '200')
    assert snapshot.settings({})[1] == 200.0
    assert snapshot.settings({'max_mb': 5, 'exclude': ['*.csv']}) == (True, 5.0, ['*.csv'])
    assert snapshot.settings({'enabled': False})[0] is False


def test_store_once_and_keeps_modes(tmp_path):
    snap = snapshot.collect(project(tmp_path / 'p'))
    lux = tmp_path / 'lux'
    target = snapshot.store(snap, str(lux))
    assert target == lux / '_code' / snap.hash
    assert (target / 'src' / 'model.py').read_text() == 'print(1)\n'
    assert os.access(target / 'run.sh', os.X_OK)
    assert (target / '.catena-snapshot.json').is_file()
    assert snapshot.store(snap, str(lux)) == target
    assert [p.name for p in (lux / '_code').iterdir()] == [snap.hash]


def test_a_run_records_and_stores_its_code(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='s1').open()
    m.submit()
    code = m.run_record()['code']
    stored = Path(m.lux_root) / '_code' / code['hash']
    assert (stored / 'clean.py').is_file()
    # the Lux data folder isn't part of the code
    assert not any(f['path'].startswith('lux/') for f in code['listed'])
    assert open_store().get_run('s1')['code']['hash'] == code['hash']
    # local jobs still run in the project folder: no snapshot block in their drivers
    assert 'catena_code=' not in m.jobs[0].script


def test_planning_doesnt_store(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='s2').open()
    assert m.code and not (Path(m.lux_root) / '_code').exists()


def test_snapshot_can_be_turned_off(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, 'snapshot: {enabled: false}\n' + PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='s3').open()
    m.submit()
    assert m.run_record()['code'] is None


def test_a_manifest_limit_refuses_the_run(fake_cluster, tmp_path):
    scripts(tmp_path)
    (tmp_path / 'weights.bin').write_bytes(b'0' * 300_000)
    path = write_manifest(tmp_path, fake_cluster.config, 'snapshot: {max_mb: 0.1}\n' + PIPELINE)
    with pytest.raises(snapshot.SnapshotTooBig):
        Manifest(str(path), _submit=False, run_id='s4').open()


def test_remote_jobs_carry_the_code_and_run_in_a_copy(remote_cluster, tmp_path):
    scripts(tmp_path)
    path = remote_manifest(tmp_path, remote_cluster)
    m = Manifest(str(path), _submit=False, run_id='r9').open()
    h = m.code['hash']
    clean, report = m.jobs[0].script, m.jobs[1].script
    # the first job carries the archive; the one after it finds it on the cluster
    assert f'<<\'CATENA_CODE_{h}\'' in clean and 'CATENA_CODE_' not in report
    for s in (clean, report):
        assert f'catena_code="$LUX_ROOT/_code/{h}"' in s
        assert 'cd "$catena_run_code"' in s
        # after LUX_ROOT is exported
        assert s.index('export LUX_ROOT=') < s.index('catena_code=')
    assert not (tmp_path / 'lux').exists()


def test_the_driver_unpacks_and_copies(tmp_path):
    """Run the driver block with bash: unpack once, per-run copy, job writes stay in the copy."""
    snap = snapshot.collect(project(tmp_path / 'p'))
    root = tmp_path / 'cluster'
    block = snapshot.driver_block(snap.hash, snap.payload(), 'END_OF_CODE')
    script = (f'export LUX_ROOT={root} LUX_RUN=r1\n{block}\n'
              'echo changed > src/model.py\npwd\n')
    out = subprocess.run(['bash', '-c', script], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == str(root / 'r1' / '_catena' / 'code')
    assert (root / '_code' / snap.hash / 'src' / 'model.py').read_text() == 'print(1)\n'
    # a second job of the same run, without the archive, finds both
    again = snapshot.driver_block(snap.hash, None, 'END_OF_CODE')
    out = subprocess.run(['bash', '-c', f'export LUX_ROOT={root} LUX_RUN=r1\n{again}\ncat src/model.py'],
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == 'changed'


def test_gc_removes_unused_snapshots(fake_cluster, tmp_path, monkeypatch):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    m = Manifest(str(path), _submit=False, run_id='g1').open()
    m.submit()
    code = Path(m.lux_root) / '_code'
    old = code / 'deadbeefdeadbeef'
    old.mkdir()
    (old / 'x.py').write_text('old')
    os.utime(old, (1, 1))
    assert main(['gc', '--dry-run']) == 0 and old.exists()
    assert main(['gc']) == 0
    assert not old.exists() and (code / m.code['hash']).is_dir()
    assert main(['gc', '--lux-root', str(tmp_path / 'elsewhere')]) == 1


def test_a_job_with_its_own_directory_stays_there(remote_cluster, tmp_path):
    scripts(tmp_path)
    body = PIPELINE.replace("job_script: clean.py", "job_script: clean.py\n      current_directory: /data/x", 1)
    path = remote_manifest(tmp_path, remote_cluster, body=body)
    m = Manifest(str(path), _submit=False, run_id='r10').open()
    clean, report = m.jobs[0].script, m.jobs[1].script
    assert 'base64 -d' in clean and 'cd "$catena_run_code"' not in clean
    assert m.jobs[0].payload()['job']['current_working_directory'] == '/data/x'
    assert 'cd "$catena_run_code"' in report
