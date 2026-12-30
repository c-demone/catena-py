# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""`catena-bench collect $RUN`: samples.jsonl -> samples.parquet (booklet Appendix B).

The runner writes JSON lines because a line is complete the moment it is written: a crash
loses nothing already measured, and there is no dependency on Arrow on the cluster. The
plan keeps results as Parquet, so this turns a finished run's lines into one table, one
row per measurement: exp, tier, step, tool, setting (as JSON), rep, metric, value, unit,
token, t. It needs pyarrow (`pip install 'catena-bench[parquet]'`).
"""
from __future__ import annotations

import json
from pathlib import Path

from .runner import SAMPLES

COLUMNS = ('exp', 'tier', 'step', 'tool', 'setting', 'rep', 'warmup', 'metric', 'value',
           'unit', 'token', 't')


def collect(run: Path) -> Path:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise SystemExit("collect needs pyarrow: pip install 'catena-bench[parquet]'") from None
    rows = {c: [] for c in COLUMNS}
    for line in (Path(run) / SAMPLES).read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if 'metric' not in r:            # skips and failures stay in the JSON lines
            continue
        for c in COLUMNS:
            v = r.get(c)
            if c == 'setting':
                v = json.dumps(v or {}, sort_keys=True)
            elif c == 'value':
                v = float(v)
            rows[c].append(v)
    schema = pa.schema([('exp', pa.string()), ('tier', pa.string()), ('step', pa.string()),
                        ('tool', pa.string()), ('setting', pa.string()),
                        ('rep', pa.int32()), ('warmup', pa.bool_()), ('metric', pa.string()),
                        ('value', pa.float64()), ('unit', pa.string()),
                        ('token', pa.string()), ('t', pa.string())])
    out = Path(run) / 'samples.parquet'
    pq.write_table(pa.table(rows, schema=schema), out)
    return out
