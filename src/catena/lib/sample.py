# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
A sample of a Lux output that sits on a cluster, copied to this machine.

catena serve's previews (C-22) show the first rows of a remote run's table by copying
its first data files over ssh. The same copy lets a run on this machine read a remote
run's output as its input (C-147):

    catena run catena.yml --cluster local --only train --from-run 20261230-1201-ab12cd \\
        --sample 64

runs `train` here, reading what the remote run's upstream jobs wrote from a sample of
up to 64 MB per output, so a step can be tried against real data without running the
whole pipeline here, or waiting for a cluster.

What a sample is
    The output's first files, in its manifest's order, until the next one would go over
    the budget (always at least the first, if it fits), kept under
    <lux root>/_samples/<run>/<job>/<output>/ with the same paths, and a `_lux.json`
    copied from the original with `files` and `rows` saying what was copied, and a
    `sample` entry saying what it was taken from:

        "sample": {"run": ..., "files": 3, "of_files": 120, "rows_of": 5000000,
                   "bytes": 61865984, "partial": true}

    A job reads it with Lux as it reads any output (lux.get_table and friends, or the
    files on $LUX_IN_<NAME>). A blob output is copied whole or not at all, since half a
    blob is rarely usable; a table is usable from any of its files.

    A sample is fetched once: a later run that samples the same output of the same run
    uses the copy already there.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from .files import FileAccessError, Files

#: the default budget per output, in MB (also catena serve's preview budget)
DEFAULT_MB = 64.0
MANIFEST = '_lux.json'


def default_mb() -> float:
    return float(os.environ.get('CATENA_SAMPLE_MAX_MB', DEFAULT_MB))


def rows_in(path: str, meta: Dict[str, Any]) -> int:
    """Rows in one data file of a table output (0 if it can't be read)."""
    try:
        if meta.get('format', 'parquet') == 'parquet':
            import pyarrow.parquet as pq
            return pq.ParquetFile(path).metadata.num_rows
        import pyarrow.dataset as ds
        return ds.dataset(path, format=meta.get('format')).count_rows()
    except Exception:
        return 0


def fetch_sample(files: Files, root: str, dest: Path, budget_mb: Optional[float] = None,
                 run: Optional[str] = None) -> Dict[str, Any]:
    """Copy a sample of the sealed output at `root` (a path on the cluster) into `dest`,
    and seal it there. Returns the sample's manifest. FileAccessError when the output
    can't be read from here, or isn't sealed, or not even its first file fits."""
    dest = Path(dest)
    done = dest / MANIFEST
    if done.is_file():
        return json.loads(done.read_text())          # fetched by an earlier run
    root = root.rstrip('/')
    text = files.read(f'{root}/{MANIFEST}')
    if not text:
        raise FileAccessError(f"{root} isn't sealed: its job hasn't finished, or failed")
    meta = json.loads(text)
    listed = [f if isinstance(f, dict) else {'path': str(f)} for f in meta.get('files') or []]
    budget = int((budget_mb if budget_mb is not None else default_mb()) * 1024 * 1024)
    tmp = dest.with_name(dest.name + '.part')
    tmp.mkdir(parents=True, exist_ok=True)
    taken, got_bytes, rows = [], 0, 0
    whole = meta.get('kind') != 'table'
    for f in listed:
        size = f.get('bytes')
        if size is not None and got_bytes + size > budget:
            if whole:
                raise FileAccessError(
                    f"{root} is a {meta.get('kind', 'blob')} of "
                    f"{sum(x.get('bytes') or 0 for x in listed) / 1024 / 1024:.0f} MB, over "
                    f"the {budget / 1024 / 1024:.0f} MB sample (--sample MB); a "
                    f"{meta.get('kind', 'blob')} is copied whole or not at all")
            break
        target = tmp / f['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            n = files.fetch(f'{root}/{f["path"]}', str(target), budget - got_bytes)
        except FileAccessError:
            if taken and not whole:
                break                                # enough for a sample
            raise
        got_bytes += n
        taken.append({**f, 'bytes': n})
        if not whole:
            rows += rows_in(str(target), meta)
    if not taken and listed:
        raise FileAccessError(f"not even the first file of {root} fits in the "
                              f"{budget / 1024 / 1024:.0f} MB sample (--sample MB)")
    partial = len(taken) < len(listed)
    sample = dict(meta, files=taken)
    if not whole:
        sample['rows'] = rows
    sample['sample'] = {'run': run, 'files': len(taken), 'of_files': len(listed),
                        'rows_of': meta.get('rows'), 'bytes': got_bytes, 'partial': partial}
    (tmp / MANIFEST).write_text(json.dumps(sample, indent=1) + '\n')
    if dest.exists():                                # another run sampled it meanwhile
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        return json.loads(done.read_text())
    tmp.rename(dest)
    return sample
