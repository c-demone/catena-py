# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E3: the Lux hand-off, lossless and cheap (booklet section 6, procedure e3.typ, C-152).

**The type matrix.** `catena-bench gen lux` writes a seeded table with every common
column type (integers of every width, floats with NaN and infinities, booleans,
strings with emoji and right-to-left text, large strings, dictionary strings, binary,
dates, timestamps with and without a time zone, decimals, lists and structs), nulls
in every column, and pipelines that hand it from language to language through Lux
Local:

    roundtrip-sdk.yml     with the SDK where one exists (Python's `lux`)
    roundtrip-plain.yml   with each library on the LUX_IN_* / LUX_OUT_* paths only

Each leg reads the previous leg's table and writes it again as its own output:
Python with pyarrow, then polars, then pandas, then R's arrow and Julia's Arrow.jl
when they're installed (`--langs`), then a bash leg that copies a blob and checks its
bytes, then Python again. A step with `measure = "roundtrip"` runs a pipeline and
compares every leg's table with the matrix, column by column: Arrow type, null count
and values (NaN equal to NaN). A difference listed in KNOWN, which docs/lux.md
describes, is counted apart from one that isn't.

**Sealing's cost.** A step with `measure = "seal"` writes the same table (`mb` of it)
four ways and times each, in a fresh process, after the table is built:

    lux        the SDK, `lux.put_table` (what a Python task usually does)
    plain      the library's own Parquet writer into $LUX_OUT_*, then the seal that
               catena's driver runs after the task (what an R or Julia task does)
    direct     the library's own Parquet writer, no Lux: the baseline
    same       pyarrow writing what put_table writes (zstd, one dataset), no Lux:
               so lux / same is Lux's own overhead, apart from codec choices

**Arrays and the contract.** `measure = "parts"` runs an array whose tasks each write a
part of one output and checks that every part is there once. `measure = "contract"`
runs a job that skips a declared output (it must fail, naming the output) and one
that writes an output it didn't declare (recorded as observed).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

#: the legs of a round trip, in order; each writes output `matrix` (bash: `bytes`)
LEGS = ('py', 'polars', 'pandas', 'r', 'julia', 'bash', 'back')
#: what each leg needs on the node, besides catena's Python
NEEDS = {'pandas': 'python:pandas', 'r': 'cmd:Rscript', 'julia': 'cmd:julia'}

#: differences docs/lux.md names ("Types across languages"): (leg, column) -> why.
#: A leg's difference is checked against this before it counts as unexpected.
KNOWN: Dict[Tuple[str, str], str] = {
    ('polars', 'string'): 'polars has one string type: string comes back as large_string',
    ('polars', 'dictionary'): 'a dictionary becomes a Categorical: its indices come back '
                              'as uint32',
    ('polars', 'binary'): 'polars has one binary type: binary comes back as large_binary',
    ('polars', 'list_int'): 'polars lists are large lists: list comes back as large_list',
    ('polars', 'struct'): "a struct's string fields come back as large_string",
}


# ── the type matrix ─────────────────────────────────────────────────────────────────

WORDS = ['alpha', 'βeta', 'שלום', 'مرحبا', '日本語', 'emoji 😀🎉', '', 'tab\tand\nnewline',
         'ñandú', "quote's \"double\""]


def matrix(rows: int, seed: int):
    """The type matrix as a pyarrow Table: the same values for a seed on any machine."""
    import datetime as dt
    from decimal import Decimal

    import pyarrow as pa
    rng = random.Random(seed)

    def nullable(gen, p=0.05):
        return [None if rng.random() < p else gen(i) for i in range(rows)]

    def ints(lo, hi):
        return nullable(lambda i: rng.randint(lo, hi))
    floats = [None if rng.random() < 0.05 else rng.choice(
        [float('nan'), float('inf'), float('-inf'), rng.uniform(-1e9, 1e9), -0.0])
        if rng.random() < 0.1 else rng.uniform(-1e6, 1e6) for _ in range(rows)]
    base_day = dt.date(2000, 1, 1)
    utc = dt.timezone.utc
    cols = {
        'int8': pa.array(ints(-128, 127), pa.int8()),
        'int16': pa.array(ints(-32768, 32767), pa.int16()),
        'int32': pa.array(ints(-2**31, 2**31 - 1), pa.int32()),
        'int64': pa.array(ints(-2**63, 2**63 - 1), pa.int64()),
        'uint8': pa.array(ints(0, 255), pa.uint8()),
        'uint16': pa.array(ints(0, 65535), pa.uint16()),
        'uint32': pa.array(ints(0, 2**32 - 1), pa.uint32()),
        'uint64': pa.array(ints(0, 2**64 - 1), pa.uint64()),
        'float32': pa.array([None if x is None else x for x in floats], pa.float32()),
        'float64': pa.array(floats, pa.float64()),
        'bool': pa.array(nullable(lambda i: rng.random() < 0.5), pa.bool_()),
        'string': pa.array(nullable(lambda i: rng.choice(WORDS) + str(i)), pa.string()),
        'large_string': pa.array(nullable(lambda i: rng.choice(WORDS) * rng.randint(1, 50)),
                                 pa.large_string()),
        'dictionary': pa.array(nullable(lambda i: rng.choice(WORDS[:5])),
                               pa.string()).dictionary_encode(),
        'binary': pa.array(nullable(lambda i: rng.randbytes(rng.randint(0, 16))), pa.binary()),
        'date': pa.array(nullable(lambda i: base_day + dt.timedelta(days=rng.randint(-40000, 40000))),
                         pa.date32()),
        'ts_naive': pa.array(nullable(lambda i: dt.datetime(2026, 1, 1) + dt.timedelta(
            microseconds=rng.randint(-10**15, 10**15))), pa.timestamp('us')),
        'ts_utc': pa.array(nullable(lambda i: dt.datetime(2026, 1, 1, tzinfo=utc) + dt.timedelta(
            microseconds=rng.randint(-10**15, 10**15))), pa.timestamp('us', tz='UTC')),
        'ts_tz_ns': pa.array(nullable(lambda i: rng.randint(-2**62, 2**62)),
                             pa.int64()).cast(pa.timestamp('ns', tz='America/Toronto')),
        'decimal': pa.array(nullable(lambda i: Decimal(rng.randint(-10**17, 10**17)).scaleb(-4)),
                            pa.decimal128(18, 4)),
        'list_int': pa.array(nullable(lambda i: [rng.randint(-100, 100) if rng.random() > 0.1
                                                 else None for _ in range(rng.randint(0, 5))]),
                             pa.list_(pa.int64())),
        'struct': pa.array(nullable(lambda i: {'a': rng.randint(0, 9), 'b': rng.choice(WORDS)}),
                           pa.struct([('a', pa.int64()), ('b', pa.string())])),
    }
    return pa.table(cols)


# ── the generated pipelines ─────────────────────────────────────────────────────────

def _py(code: str) -> str:
    return '#!/usr/bin/env python3\n' + code.strip() + '\n'


SDK = {
    'py': _py('''
# first leg: the matrix, through the SDK
import lux, pyarrow.parquet as pq
lux.put_table("matrix", pq.read_table("CBWORKDIR/matrix.parquet"))
'''),
    'polars': _py('''
import lux
lux.put_table("matrix", lux.get_table("matrix", to="polars").collect())
'''),
    'pandas': _py('''
import lux
lux.put_table("matrix", lux.get_table("matrix", to="pandas"))
'''),
    'back': _py('''
import lux
lux.put_table("matrix", lux.get_table("matrix", to="arrow"))
'''),
}
PLAIN = {
    'py': _py('''
# first leg: the matrix, with pyarrow on the LUX_* paths only
import os, pyarrow.parquet as pq
out = os.environ["LUX_OUT_MATRIX"]; os.makedirs(out, exist_ok=True)
pq.write_table(pq.read_table("CBWORKDIR/matrix.parquet"), f"{out}/part-0.parquet")
'''),
    'polars': _py('''
import os, polars as pl
out = os.environ["LUX_OUT_MATRIX"]; os.makedirs(out, exist_ok=True)
pl.read_parquet(os.environ["LUX_IN_MATRIX"] + "/*.parquet").write_parquet(f"{out}/part-0.parquet")
'''),
    'pandas': _py('''
import os, pandas as pd
out = os.environ["LUX_OUT_MATRIX"]; os.makedirs(out, exist_ok=True)
# dtype_backend="pyarrow" keeps every type (docs/lux.md); NumPy's default doesn't
pd.read_parquet(os.environ["LUX_IN_MATRIX"], dtype_backend="pyarrow").to_parquet(
    f"{out}/part-0.parquet", index=False)
'''),
    'back': _py('''
import os, pyarrow.parquet as pq
out = os.environ["LUX_OUT_MATRIX"]; os.makedirs(out, exist_ok=True)
pq.write_table(pq.read_table(os.environ["LUX_IN_MATRIX"]), f"{out}/part-0.parquet")
'''),
}
# R and Julia have no Lux SDK yet: both pipelines use plain Arrow on the paths
R_LEG = '''#!/usr/bin/env Rscript
library(arrow)
out <- Sys.getenv("LUX_OUT_MATRIX"); dir.create(out, recursive = TRUE)
t <- open_dataset(Sys.getenv("LUX_IN_MATRIX"))
write_parquet(as_arrow_table(t), file.path(out, "part-0.parquet"))
'''
JULIA_LEG = '''#!/usr/bin/env julia
using Arrow, Parquet2, DataFrames
out = ENV["LUX_OUT_MATRIX"]; mkpath(out)
src = filter(f -> endswith(f, ".parquet"), readdir(ENV["LUX_IN_MATRIX"], join=true))
Parquet2.writefile(joinpath(out, "part-0.parquet"), DataFrame(Parquet2.Dataset(src[1])))
'''
BASH_LEG = '''#!/bin/bash
# a blob: the previous leg's files, copied, with their SHA-256 beside them
set -euo pipefail
mkdir -p "$LUX_OUT_BYTES"
cp "$LUX_IN_MATRIX"/*.parquet "$LUX_OUT_BYTES"/
( cd "$LUX_OUT_BYTES" && sha256sum *.parquet > SHA256SUMS )
'''


def available_langs() -> List[str]:
    """The legs this machine can run, beside Python with pyarrow (assumed the same on the
    compute nodes, as the booklet's one image on every node is)."""
    from importlib.util import find_spec
    out = [leg for leg in ('polars', 'pandas') if find_spec(leg) is not None]
    out += [leg for leg, cmd in (('r', 'Rscript'), ('julia', 'julia')) if shutil.which(cmd)]
    return out


def write_pipelines(folder: Path, rows: int, seed: int, langs: List[str]) -> Dict[str, Any]:
    """The matrix and both round-trip pipelines, plus the array and contract ones."""
    import pyarrow.parquet as pq
    folder.mkdir(parents=True, exist_ok=True)
    table = matrix(rows, seed)
    pq.write_table(table, folder / 'matrix.parquet')
    legs = [leg for leg in LEGS if leg in ('py', 'bash', 'back') or leg in langs]
    for kind, scripts in (('sdk', SDK), ('plain', PLAIN)):
        jobs, prev, last_table = [], None, None
        for leg in legs:
            name = f'{leg}_leg'
            script = folder / f'{kind}-{leg}.{"R" if leg == "r" else "jl" if leg == "julia" else "sh" if leg == "bash" else "py"}'
            text = (R_LEG if leg == 'r' else JULIA_LEG if leg == 'julia' else BASH_LEG
                    if leg == 'bash' else scripts[leg])
            script.write_text(text)
            script.chmod(0o755)
            lines = [f'  - {name}:', f'      job_script: {script.name}']
            out = 'bytes: {kind: blob}' if leg == 'bash' else 'matrix: {kind: table}'
            lines.append(f'      outputs: {{{out}}}')
            if prev:
                # the bash leg checks bytes; the leg after it reads the table before it
                src = prev if prev != 'bash_leg' else last_table
                lines.append(f'      inputs: {{matrix: {src}.matrix}}')
                if prev == 'bash_leg':
                    lines.append('      dependencies: {afterok: [bash_leg]}')
            lines.append('      job: *small')
            jobs += lines
            if leg != 'bash':
                last_table = name
            prev = name
        (folder / f'roundtrip-{kind}.yml').write_text(
            '---\n'
            f'# catena-bench gen lux --seed {seed} --rows {rows}: the type matrix from '
            f'language to language ({kind})\n'
            'version: 1.0\ncluster_profile: bench      # overridden with catena run --cluster\n'
            'job_options:\n  - small: &small {cpus_per_task: 1, tasks: 1, memory_per_node: 1024, '
            'time_limit: 10}\njobs:\n' + '\n'.join(jobs) + '\n')
    info = {'rows': rows, 'seed': seed, 'legs': legs, 'columns': table.column_names}
    (folder / 'lux.json').write_text(json.dumps(info, indent=1) + '\n')
    # the runner reads a generated folder's job count from dag.json
    (folder / 'dag.json').write_text(json.dumps({'jobs': len(legs)}) + '\n')
    return info


def write_parts(folder: Path, tasks: int) -> Path:
    """An array whose tasks each write one part of a single output."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'part.py').write_text(_py('''
import os, lux, pyarrow as pa
i = int(os.environ["CATENA_ARRAY_INDEX"])
lux.put_table("parts", pa.table({"task": [i] * 10, "row": list(range(10))}))
'''))
    path = folder / 'array-parts.yml'
    path.write_text(
        '---\n# catena-bench E3: one output from every task of an array\n'
        'version: 1.0\ncluster_profile: bench\n'
        'job_options:\n  - small: &small {cpus_per_task: 1, tasks: 1, memory_per_node: 256, '
        'time_limit: 10}\njobs:\n'
        f'  - parts:\n      job_script: part.py\n      array: {tasks}\n'
        '      outputs: {parts: {kind: table}}\n      job: *small\n')
    return path


def write_contract(folder: Path) -> Path:
    """A job that skips a declared output, and one that writes an undeclared one."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'contract-errors.yml'
    path.write_text(
        '---\n# catena-bench E3: a job breaking the Lux contract each way\n'
        'version: 1.0\ncluster_profile: bench\n'
        'job_options:\n  - small: &small {cpus_per_task: 1, tasks: 1, memory_per_node: 64, '
        'time_limit: 5}\njobs:\n'
        '  - skips_output:\n      command: "echo I declared result and wrote nothing"\n'
        '      outputs: {result: {kind: blob}}\n      job: *small\n'
        '  - writes_undeclared:\n'
        '      command: "mkdir -p $LUX_ROOT/$LUX_RUN/$LUX_TASK/extra && echo x > '
        '$LUX_ROOT/$LUX_RUN/$LUX_TASK/extra/file.txt"\n'
        '      job: *small\n')
    return path


# ── comparing tables ────────────────────────────────────────────────────────────────

def _norm(v: Any) -> Any:
    """A value for comparison: NaN equal to NaN, dictionaries and decimals by value."""
    if isinstance(v, float) and math.isnan(v):
        return 'NaN'
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    return v


def compare(want, got) -> List[Dict[str, Any]]:
    """One row per column: same, or what differs (missing, type, nulls, values)."""
    import pyarrow as pa
    rows = []
    for name in want.column_names:
        a = want.column(name)
        if name not in got.column_names:
            rows.append({'column': name, 'same': False, 'diff': 'missing'})
            continue
        b = got.column(name)
        diffs = []
        if a.type != b.type:
            diffs.append(f'type {a.type} -> {b.type}')
        if a.null_count != b.null_count:
            diffs.append(f'nulls {a.null_count} -> {b.null_count}')
        av = a.combine_chunks() if isinstance(a, pa.ChunkedArray) else a
        bv = b.combine_chunks() if isinstance(b, pa.ChunkedArray) else b
        if pa.types.is_dictionary(av.type):
            av = av.dictionary_decode()
        if pa.types.is_dictionary(bv.type):
            bv = bv.dictionary_decode()
        av, bv = _comparable(av, bv)
        x, y = [_norm(v) for v in av.to_pylist()], [_norm(v) for v in bv.to_pylist()]
        if x != y:
            bad = sum(1 for p, q in zip(x, y) if p != q) + abs(len(x) - len(y))
            diffs.append(f'{bad} values differ')
        rows.append({'column': name, 'same': not diffs, 'diff': '; '.join(diffs)})
    return rows


def _comparable(a, b):
    """Dates and times as their stored integers, in one unit, so values compare without
    Python's datetime (which can't hold nanoseconds, or the matrix's far dates, without
    pandas). `b` is cast to `a`'s type first when they differ (a type change is reported
    on its own)."""
    import pyarrow as pa
    temporal = (pa.types.is_timestamp, pa.types.is_date, pa.types.is_time,
                pa.types.is_duration)
    if not any(t(a.type) for t in temporal):
        return a, b
    if b.type != a.type:
        try:
            b = b.cast(a.type, safe=False)
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
            return a.cast(pa.string()), b.cast(pa.string())
    width = pa.int32() if a.type.bit_width == 32 else pa.int64()
    plain = (lambda arr: arr.cast(pa.timestamp(arr.type.unit)) if pa.types.is_timestamp(arr.type)
             and arr.type.tz else arr)
    return plain(a).view(width), plain(b).view(width)


def leg_tables(lux_root: Path, run_id: str, legs: List[str]):
    """Each leg's sealed table (the bash leg's blob is checked separately)."""
    import pyarrow.dataset as ds
    out = {}
    for leg in legs:
        if leg == 'bash':
            continue
        path = lux_root / run_id / f'{leg}_leg' / 'matrix'
        if (path / '_lux.json').is_file():
            out[leg] = ds.dataset(str(path), format='parquet').to_table()
    return out


def check_bytes(lux_root: Path, run_id: str) -> Optional[bool]:
    """The bash leg's blob: its files match the SHA-256 sums it wrote."""
    blob = lux_root / run_id / 'bash_leg' / 'bytes'
    sums = blob / 'SHA256SUMS'
    if not sums.is_file():
        return None
    for line in sums.read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        if hashlib.sha256((blob / name.strip()).read_bytes()).hexdigest() != digest:
            return False
    return True


def run_roundtrip(spec: dict, values: Dict[str, Any], expand: Callable, log: Path,
                  env: Dict[str, str], timeout: float) -> Dict[str, Any]:
    """Run one round-trip pipeline and compare every leg with the matrix."""
    import pyarrow.parquet as pq
    work, token = Path(values['work']), str(values['token'])
    info = json.loads((work / 'lux.json').read_text())
    lux_root = work / 'lux'
    env = {**env, 'LUX_ROOT': str(lux_root)}
    cmd = expand(spec['roundtrip'], values)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, 'w') as out:
        out.write(f'$ {cmd}\n')
        out.flush()
        t0 = time.monotonic()
        p = subprocess.run(cmd, shell=True, executable='/bin/bash', cwd=work, env=env,
                           stdout=out, stderr=subprocess.STDOUT, timeout=timeout)
    m: Dict[str, Any] = {'run_s': round(time.monotonic() - t0, 2), 'exit_code': p.returncode}
    want = pq.read_table(work / 'matrix.parquet')
    tables = leg_tables(lux_root, token, info['legs'])
    report, unexpected, known, missing = [], 0, 0, 0
    for leg in info['legs']:
        if leg == 'bash':
            ok = check_bytes(lux_root, token)
            report.append({'leg': leg, 'column': '(bytes)', 'same': bool(ok),
                           'diff': '' if ok else 'missing' if ok is None else 'sha256 differs'})
            unexpected += 0 if ok else 1
            continue
        if leg not in tables:
            missing += 1
            report.append({'leg': leg, 'column': '*', 'same': False, 'diff': 'no sealed output'})
            continue
        for row in compare(want, tables[leg]):
            row['leg'] = leg
            if not row['same']:
                why = _known(leg, row['column'], row['diff'], info['legs'])
                if why is not None:
                    row['known'] = why
                    known += 1
                else:
                    unexpected += 1
            report.append(row)
    (Path(values['run']) / f"compare-{values.get('pipeline', 'sdk')}-{token}.json").write_text(
        json.dumps(report, indent=1, default=str) + '\n')
    m.update(unexpected_diffs=unexpected, known_diffs=known, legs_missing=missing,
             legs=len(info['legs']), columns=len(info['columns']))
    bad = [f"{r['leg']}.{r['column']}: {r['diff']}" for r in report
           if not r['same'] and 'known' not in r]
    if bad:
        m['note'] = '; '.join(bad[:6]) + (f' and {len(bad) - 6} more' if len(bad) > 6 else '')
    return m


def _known(leg: str, column: str, diff: str, legs: List[str]) -> Optional[str]:
    """Why a difference is expected, or None. A leg after pandas or polars inherits
    their changes (it reads what they wrote), so those count as known too."""
    order = [x for x in legs if x != 'bash']
    upto = order[:order.index(leg) + 1] if leg in order else [leg]
    for earlier in reversed(upto):
        why = KNOWN.get((earlier, column))
        if why is not None and 'values differ' not in diff and 'nulls' not in diff:
            return why or f'{earlier} changes {column}'
    return None


# ── sealing's cost ──────────────────────────────────────────────────────────────────

def cost_table(mb: float, seed: int = 3):
    """About `mb` MB of numbers and short strings: what a pipeline's tables look like."""
    import numpy as np
    import pyarrow as pa
    rows = int(mb * 1024 * 1024 / 80)
    g = np.random.default_rng(seed)
    cols = {f'f{i}': g.standard_normal(rows) for i in range(6)}
    cols.update({f'i{i}': g.integers(0, 1_000_000, rows) for i in range(2)})
    cols['key'] = pa.array(g.integers(0, 50_000, rows).astype(str))
    return pa.table(cols)


def write_once(how: str, lib: str, mb: float, out: Path) -> Dict[str, Any]:
    """What `python -m catena_bench.handoff write` does: build the table, then time
    one write of it."""
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq
    table = cost_table(mb)
    data = table
    if lib == 'polars':
        import polars as pl
        data = pl.from_arrow(table)
    elif lib == 'pandas':
        data = table.to_pandas()
    shutil.rmtree(out, ignore_errors=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    import lux                                  # imported before the clock, as in a task
    sealing = 0.0
    t0 = time.perf_counter()
    if how == 'lux':
        os.environ['LUX_OUT_T'] = str(out)
        lux.put_table('t', data)
    elif how in ('plain', 'direct'):
        out.mkdir()
        f = out / 'part-0.parquet'
        if lib == 'polars':
            data.write_parquet(f)
        elif lib == 'pandas':
            data.to_parquet(f, index=False)
        else:
            pq.write_table(data, f)
        if how == 'plain':
            t1 = time.perf_counter()
            lux.seal(out)                       # what catena's driver runs after the task
            sealing = time.perf_counter() - t1
    elif how == 'same':
        ds.write_dataset(table, out, format='parquet', basename_template='part-{i}.parquet',
                         max_rows_per_file=10_000_000, min_rows_per_group=1_000_000,
                         max_rows_per_group=1_000_000,
                         file_options=ds.ParquetFileFormat().make_write_options(compression='zstd'))
    else:
        raise ValueError(how)
    seconds = time.perf_counter() - t0
    size = sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
    shutil.rmtree(out, ignore_errors=True)
    return {'seconds': round(seconds, 4), 'seal_seconds': round(sealing, 4), 'bytes': size,
            'rows': table.num_rows}


def seal_once(spec: dict, values: Dict[str, Any], expand: Callable, log: Path,
              env: Dict[str, str]) -> Dict[str, Any]:
    cmd = expand(spec['seal'], values)
    log.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(cmd, shell=True, executable='/bin/bash', env=env, capture_output=True,
                       text=True, timeout=3600)
    log.write_text(f'$ {cmd}\n{p.stdout}{p.stderr}')
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {'note': f'exit {p.returncode}: {p.stderr[-300:]}'}
    out = {'write_s': r['seconds'], 'write_mb': round(r['bytes'] / 1024 / 1024, 1)}
    if r.get('seal_seconds'):
        out['seal_s'] = r['seal_seconds']       # the seal alone, inside write_s
    return out


# ── arrays and the contract ─────────────────────────────────────────────────────────

def run_and_wait(cmd: str, work: Path, env: Dict[str, str], log: Path, timeout: float) -> int:
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, 'w') as out:
        out.write(f'$ {cmd}\n')
        out.flush()
        return subprocess.run(cmd, shell=True, executable='/bin/bash', cwd=work, env=env,
                              stdout=out, stderr=subprocess.STDOUT, timeout=timeout).returncode


def check_parts(lux_root: Path, run_id: str, tasks: int) -> Dict[str, Any]:
    import pyarrow.dataset as ds
    out = lux_root / run_id / 'parts' / 'parts'
    sealed = (out / '_lux.json').is_file()
    m: Dict[str, Any] = {'sealed': int(sealed)}
    if not sealed:
        m.update(parts_missing=tasks, parts_doubled=0)
        return m
    t = ds.dataset(str(out), format='parquet').to_table()
    seen: Dict[int, int] = {}
    for task in t.column('task').to_pylist():
        seen[task] = seen.get(task, 0) + 1
    m['parts_missing'] = sum(1 for i in range(tasks) if i not in seen)
    m['parts_doubled'] = sum(1 for i, n in seen.items() if n != 10)
    return m


def check_contract(lux_root: Path, run_id: str, code: int, log_text: str) -> Dict[str, Any]:
    """skips_output must fail and name its output; writes_undeclared is observed."""
    from catena.store import open_store
    rec = open_store().get_run(run_id) or {}
    states = {j['name']: j.get('state') for j in rec.get('jobs') or []}
    errs = ''
    for path in (Path(rec.get('log_dir') or '/nonexistent'),
                 lux_root / run_id / '_catena' / 'logs'):
        if path.is_dir():
            errs += ''.join(f.read_text(errors='replace') for f in path.glob('skips_output*.err'))
    named = "output 'result' was declared but never written" in errs
    ok = code != 0 and states.get('skips_output') == 'FAILED' and named
    extra = (lux_root / run_id / 'writes_undeclared' / 'extra' / 'file.txt').exists()
    return {'contract_broken': 0 if ok else 1,
            'undeclared_kept': int(extra),
            'note': (f"skips_output: {states.get('skips_output')}, message "
                     f"{'named the output' if named else 'missing'}; writes_undeclared: "
                     f"{states.get('writes_undeclared')}, its file "
                     f"{'left in place, unsealed and unrecorded' if extra else 'not there'}")}


if __name__ == '__main__':             # python -m catena_bench.handoff write HOW LIB MB OUT
    if len(sys.argv) == 6 and sys.argv[1] == 'write':
        print(json.dumps(write_once(sys.argv[2], sys.argv[3], float(sys.argv[4]),
                                    Path(sys.argv[5]))))
    else:
        sys.exit('usage: python -m catena_bench.handoff write lux|plain|direct|same '
                 'pyarrow|polars|pandas MB OUT')
