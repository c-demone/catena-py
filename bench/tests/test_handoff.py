# SPDX-License-Identifier: AGPL-3.0-only
"""E3's harness: the type matrix, comparing tables, the generated pipelines."""
import json

import pytest

pa = pytest.importorskip('pyarrow')

from catena_bench import handoff  # noqa: E402


def test_matrix_is_the_same_for_a_seed_and_has_every_type():
    a, b = handoff.matrix(300, 3), handoff.matrix(300, 3)
    assert all(r['same'] for r in handoff.compare(a, b))     # (equals() has NaN != NaN)
    types = {str(f.type) for f in a.schema}
    for t in ('int8', 'uint64', 'float', 'bool', 'large_string', 'binary', 'date32[day]',
              'timestamp[us, tz=UTC]', 'timestamp[ns, tz=America/Toronto]', 'decimal128(18, 4)'):
        assert t in types, t
    assert all(a.column(n).null_count > 0 for n in a.column_names)


def test_compare_names_what_changed():
    want = pa.table({'i': pa.array([1, None, 3], pa.int64()),
                     'f': pa.array([float('nan'), 1.0, None])})
    same = handoff.compare(want, want)
    assert all(r['same'] for r in same)              # NaN equals NaN
    got = pa.table({'i': pa.array([1.0, None, 3.0]), 'f': pa.array([None, 1.0, None])})
    rows = {r['column']: r for r in handoff.compare(want, got)}
    assert 'type int64 -> double' in rows['i']['diff']
    assert 'nulls 1 -> 2' in rows['f']['diff']


def test_known_differences_carry_to_later_legs_but_not_lost_values():
    legs = ['py', 'polars', 'pandas', 'bash', 'back']
    assert handoff._known('polars', 'string', 'type string -> large_string', legs)
    assert handoff._known('back', 'string', 'type string -> large_string', legs)
    assert handoff._known('py', 'string', 'type string -> large_string', legs) is None
    assert handoff._known('back', 'string', '3 values differ', legs) is None


def test_pipelines_hand_the_table_from_leg_to_leg(tmp_path):
    info = handoff.write_pipelines(tmp_path, 50, 3, ['polars'])
    assert info['legs'] == ['py', 'polars', 'bash', 'back']
    text = (tmp_path / 'roundtrip-sdk.yml').read_text()
    assert 'inputs: {matrix: py_leg.matrix}' in text
    assert 'inputs: {matrix: polars_leg.matrix}' in text      # bash and back read polars'
    assert 'dependencies: {afterok: [bash_leg]}' in text
    assert json.loads((tmp_path / 'dag.json').read_text())['jobs'] == 4
    assert (tmp_path / 'matrix.parquet').stat().st_size > 0


def test_check_parts(tmp_path):
    import pyarrow.parquet as pq
    out = tmp_path / 'r1' / 'parts' / 'parts'
    out.mkdir(parents=True)
    pq.write_table(pa.table({'task': [0] * 10 + [1] * 20, 'row': list(range(30))}),
                   out / 'p.parquet')
    (out / '_lux.json').write_text('{}')
    m = handoff.check_parts(tmp_path, 'r1', 3)
    assert m == {'sealed': 1, 'parts_missing': 1, 'parts_doubled': 1}
