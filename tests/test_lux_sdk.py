# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import json

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import polars as pl
import pytest

import lux
from catena.lib.lux import task_env


@pytest.fixture
def as_task(tmp_path, monkeypatch):
    def _as(name, inputs=None, outputs=None):
        for key, value in task_env(str(tmp_path), 'run1', name, inputs, outputs).items():
            monkeypatch.setenv(key, value)
    return _as


def test_parquet_table_roundtrip_split_across_files(as_task):
    as_task('clean', outputs={'rates': {}})
    table = pa.table({'id': list(range(2500)), 'v': [i * 0.5 for i in range(2500)]})
    dest = lux.put_table('rates', table, max_rows_per_file=1000)

    meta = lux.read_manifest(dest)
    assert meta['kind'] == 'table' and meta['format'] == 'parquet'
    assert meta['rows'] == 2500 and len(meta['files']) == 3
    assert meta['schema'] == [{'name': 'id', 'type': 'int64'}, {'name': 'v', 'type': 'double'}]
    assert meta['producer']['task'] == 'clean' and meta['producer']['run'] == 'run1'

    as_task('model', inputs={'rates': 'clean.rates'})
    dataset = lux.get_table('rates')
    assert dataset.count_rows() == 2500
    assert dataset.to_table(filter=ds.field('id') < 10).num_rows == 10
    assert lux.get_table('rates', to='polars').select(pl.len()).collect().item() == 2500


def test_directory_readable_without_sdk(as_task):
    as_task('clean', outputs={'rates': {}})
    dest = lux.put_table('rates', pa.table({'a': [1, 2, 3]}))
    # _lux.json is ignored by plain Arrow readers (underscore prefix)
    assert ds.dataset(str(dest), format='parquet').count_rows() == 3


def test_arrow_ipc_from_polars_and_pandas(as_task):
    import pandas as pd
    as_task('t', outputs={'fast': {}, 'pd': {}})
    lux.put_table('fast', pl.DataFrame({'a': [1, 2, 3]}), format='arrow')
    lux.put_table('pd', pd.DataFrame({'b': [1.5]}))
    as_task('u', inputs={'fast': 't.fast', 'pd': 't.pd'})
    assert lux.get_table('fast', to='arrow').column('a').to_pylist() == [1, 2, 3]
    assert lux.get_table('pd', to='arrow').column('b').to_pylist() == [1.5]


def test_streaming_record_batch_reader(as_task):
    as_task('t', outputs={'big': {}})
    schema = pa.schema([('x', pa.int64())])
    batches = (pa.record_batch([pa.array(range(i, i + 100))], schema=schema) for i in range(0, 1000, 100))
    reader = pa.RecordBatchReader.from_batches(schema, batches)
    meta = lux.read_manifest(lux.put_table('big', reader, format='arrow'))
    assert meta['rows'] == 1000


def test_blob_dir_and_put_blob(as_task, tmp_path):
    as_task('train', outputs={'model': {}, 'files': {}})
    with lux.blob_dir('model') as d:
        (d / 'weights.bin').write_bytes(b'\x00' * 10)
    src = tmp_path / 'notes.txt'
    src.write_text('hello')
    lux.put_blob('files', src)

    as_task('serve', inputs={'model': 'train.model', 'files': 'train.files'})
    assert (lux.get_blob('model') / 'weights.bin').stat().st_size == 10
    assert (lux.get_blob('files') / 'notes.txt').read_text() == 'hello'


def test_failed_write_leaves_nothing_behind(as_task):
    as_task('t', outputs={'model': {}})
    with pytest.raises(RuntimeError):
        with lux.blob_dir('model') as d:
            (d / 'partial').write_text('x')
            raise RuntimeError('boom')
    out = lux.out_path('model')
    assert not out.exists()
    assert not any(p.name.startswith('.model.tmp') for p in out.parent.iterdir())


def test_kind_mismatch_and_unsealed_inputs(as_task):
    as_task('a', outputs={'m': {}})
    with lux.blob_dir('m') as d:
        (d / 'f').write_text('x')
    as_task('b', inputs={'m': 'a.m', 'missing': 'a.never'})
    with pytest.raises(TypeError, match='is a blob'):
        lux.get_table('m')
    with pytest.raises(FileNotFoundError, match='not a sealed Lux object'):
        lux.get_blob('missing')


def test_undeclared_name_gives_helpful_error(as_task):
    as_task('a')
    with pytest.raises(KeyError, match="LUX_OUT_RATES is not set"):
        lux.out_path('rates')


@pytest.mark.parametrize('files, kind, fmt', [
    ({'a.parquet': 'parquet', 'b.parquet': 'parquet'}, 'table', 'parquet'),
    ({'a.arrow': 'arrow'}, 'table', 'arrow'),
    ({'model.pt': 'bytes', 'a.parquet': 'parquet'}, 'blob', None),
])
def test_seal_detects_kind(tmp_path, files, kind, fmt):
    table = pa.table({'x': [1, 2]})
    for name, how in files.items():
        if how == 'parquet':
            pq.write_table(table, tmp_path / name)
        elif how == 'arrow':
            with pa.ipc.new_file(str(tmp_path / name), table.schema) as w:
                w.write_table(table)
        else:
            (tmp_path / name).write_bytes(b'x')
    meta = lux.seal(tmp_path)
    assert meta['kind'] == kind
    assert meta.get('format') == fmt
    if kind == 'table':
        assert meta['rows'] == 2 * len(files)
    assert json.loads((tmp_path / '_lux.json').read_text())['kind'] == kind


def test_cli_seal_and_inspect(tmp_path, capsys):
    from lux.__main__ import main
    (tmp_path / 'f.txt').write_text('x')
    assert main(['seal', str(tmp_path)]) == 0
    assert main(['inspect', str(tmp_path)]) == 0
    assert '"kind": "blob"' in capsys.readouterr().out
    assert main(['bogus']) == 2


def test_pandas_round_trip_keeps_every_type(as_task):
    # E3: pandas' default NumPy columns turn integers with nulls into floats and NaN
    # into null. to="pandas" gives Arrow-backed columns, which keep both.
    pd = pytest.importorskip('pandas')
    as_task('make', outputs={'t': {}})
    big = 2**62 + 1                                     # not exact as a float
    table = pa.table({'i': pa.array([big, None, 3], pa.int64()),
                      'f': pa.array([float('nan'), None, 1.5], pa.float64()),
                      'u': pa.array([2**64 - 1, None, 0], pa.uint64())})
    lux.put_table('t', table)
    as_task('read', inputs={'t': 'make.t'}, outputs={'t2': {}})
    df = lux.get_table('t', to='pandas')
    assert isinstance(df, pd.DataFrame)
    lux.put_table('t2', df)
    as_task('check', inputs={'t2': 'read.t2'})
    back = lux.get_table('t2', to='arrow')
    assert back.schema == table.schema
    assert back.column('i').to_pylist() == [big, None, 3]
    f = back.column('f').to_pylist()
    assert f[0] != f[0] and f[1] is None                 # NaN stays NaN, null stays null


def test_put_table_writes_whole_row_groups(as_task):
    # E3: every incoming batch used to become its own row group
    as_task('rg', outputs={'t': {}})
    batches = [pa.record_batch({'x': list(range(i * 1000, (i + 1) * 1000))}) for i in range(50)]
    dest = lux.put_table('t', pa.Table.from_batches(batches))
    files = sorted(dest.glob('*.parquet'))
    assert len(files) == 1 and pq.ParquetFile(files[0]).metadata.num_row_groups == 1
