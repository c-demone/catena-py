# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Lux: language-neutral data handoff between Catena tasks.

This is the pure-Python reference implementation of the Lux v1 on-disk spec
(see docs/lux.md). The Rust `lux` project will replace it with a binary and
PyO3 bindings exposing the same functions, so scripts that `import lux` keep
working unchanged.

A Lux object is a directory holding data files plus a `_lux.json` manifest.
The manifest is written last and the directory is renamed into place, so if
`_lux.json` exists the object is complete. Readers in any language can skip
the SDK entirely: Arrow/Parquet readers ignore files starting with `_`.

Kinds:
    table -> Parquet dataset (default, compressed, chunked) or Arrow IPC (mmap, fastest reads)
    blob  -> any files (models, images, text, binaries)
"""
import json
import os
import shutil
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Union

SPEC_VERSION = 1
MANIFEST = "_lux.json"


# ---------- paths ----------

def _env_path(prefix: str, name: str) -> Path:
    key = f"{prefix}{name.upper()}"
    try:
        return Path(os.environ[key])
    except KeyError:
        raise KeyError(f"{key} is not set - is '{name}' declared in the task's "
                       f"{'inputs' if prefix == 'LUX_IN_' else 'outputs'} in the manifest?") from None


def out_path(name: str) -> Path:
    return _env_path("LUX_OUT_", name)


def in_path(name: str) -> Path:
    return _env_path("LUX_IN_", name)


def read_manifest(path: Union[str, Path]) -> Dict[str, Any]:
    m = Path(path) / MANIFEST
    if not m.is_file():
        raise FileNotFoundError(f"{path} is not a sealed Lux object (no {MANIFEST})")
    return json.loads(m.read_text())


# ---------- atomic write ----------

@contextmanager
def _staging(dest: Path):
    """Write into a hidden temp dir next to dest, then rename into place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp-{os.getpid()}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    try:
        yield tmp
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if dest.exists():
        shutil.rmtree(dest)
    os.replace(tmp, dest)


def _write_manifest(obj_dir: Path, meta: Dict[str, Any]) -> None:
    meta = {
        "lux": SPEC_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "producer": {
            "task": os.environ.get("LUX_TASK"),
            "run": os.environ.get("LUX_RUN"),
            "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
            "host": socket.gethostname(),
        },
        **meta,
    }
    (obj_dir / MANIFEST).write_text(json.dumps(meta, indent=2))


def _file_list(obj_dir: Path):
    return [
        {"path": str(p.relative_to(obj_dir)), "bytes": p.stat().st_size}
        for p in sorted(obj_dir.rglob("*"))
        if p.is_file() and p.name != MANIFEST
    ]


# ---------- tables ----------

def _to_arrow(data):
    """Accept pyarrow Table/RecordBatchReader, polars, or pandas."""
    import pyarrow as pa
    if isinstance(data, (pa.Table, pa.RecordBatchReader)):
        return data
    mod = type(data).__module__
    if mod.startswith("polars"):
        if hasattr(data, "collect"):          # LazyFrame
            data = data.collect(engine="streaming")
        return data.to_arrow()
    if mod.startswith("pandas"):
        return pa.Table.from_pandas(data, preserve_index=False)
    raise TypeError(f"don't know how to convert {type(data)} to Arrow")


def put_table(name: str, data, format: str = "parquet",
              max_rows_per_file: int = 10_000_000) -> Path:
    """
    Write a table output. `data` may be larger than memory if passed as a
    pyarrow.RecordBatchReader (batches are streamed to disk).
    """
    import pyarrow as pa
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq

    dest = out_path(name)
    data = _to_arrow(data)

    with _staging(dest) as tmp:
        if format == "parquet":
            ds.write_dataset(
                data, tmp, format="parquet",
                basename_template="part-{i}.parquet",
                max_rows_per_file=max_rows_per_file,
                # whole row groups: without a minimum every incoming batch became its
                # own small row group (80 for a 200 MB table), which wrote 2.2 times
                # slower and 25% bigger than pyarrow's own writer (test plan E3)
                min_rows_per_group=min(max_rows_per_file, 1_000_000),
                max_rows_per_group=min(max_rows_per_file, 1_000_000),
                file_options=ds.ParquetFileFormat().make_write_options(compression="zstd"),
            )
            files = sorted(tmp.glob("*.parquet"))
            rows = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
            schema = pq.read_schema(files[0]) if files else data.schema
        elif format == "arrow":
            rows = 0
            with pa.OSFile(str(tmp / "data.arrow"), "wb") as sink:
                with pa.ipc.new_file(sink, data.schema) as w:
                    batches = data.to_batches() if isinstance(data, pa.Table) else data
                    for b in batches:
                        w.write_batch(b)
                        rows += b.num_rows
            schema = data.schema
        else:
            raise ValueError("format must be 'parquet' or 'arrow'")

        _write_manifest(tmp, {
            "kind": "table",
            "format": format,
            "rows": rows,
            "schema": [{"name": f.name, "type": str(f.type)} for f in schema],
            "files": _file_list(tmp),
        })
    return dest


def get_table(name: str, to: str = "dataset"):
    """
    Read a table input lazily.
      to="dataset" -> pyarrow.dataset.Dataset (column/row filtering before load)
      to="polars"  -> polars.LazyFrame
      to="arrow"   -> pyarrow.Table (loads everything)
      to="pandas"  -> pandas.DataFrame with Arrow-backed columns (loads everything).
                      Every type survives a round trip through put_table; pandas'
                      default NumPy columns would turn integers with nulls into
                      floats and NaN into null (test plan E3)
    """
    import pyarrow.dataset as ds

    src = in_path(name)
    meta = read_manifest(src)
    if meta["kind"] != "table":
        raise TypeError(f"input '{name}' is a {meta['kind']}, not a table")
    files = [str(src / f["path"]) for f in meta["files"]]
    fmt = "ipc" if meta["format"] == "arrow" else "parquet"

    if to == "polars":
        import polars as pl
        return pl.scan_ipc(files) if fmt == "ipc" else pl.scan_parquet(files)
    dataset = ds.dataset(files, format=fmt)
    if to == "pandas":
        import pandas as pd
        return dataset.to_table().to_pandas(types_mapper=pd.ArrowDtype)
    return dataset.to_table() if to == "arrow" else dataset


# ---------- blobs ----------

@contextmanager
def blob_dir(name: str):
    """
    Write any files into the yielded directory; it is sealed on exit.
        with lux.blob_dir("model") as d:
            torch.save(m, d / "model.pt")
    """
    dest = out_path(name)
    with _staging(dest) as tmp:
        yield tmp
        _write_manifest(tmp, {"kind": "blob", "files": _file_list(tmp)})


def put_blob(name: str, *paths: Union[str, Path], move: bool = False) -> Path:
    """Copy (or move, cheap on the same filesystem) files/dirs into a blob output."""
    with blob_dir(name) as d:
        for p in map(Path, paths):
            target = d / p.name
            if move:
                shutil.move(str(p), target)
            elif p.is_dir():
                shutil.copytree(p, target)
            else:
                shutil.copy2(p, target)
    return out_path(name)


def get_blob(name: str) -> Path:
    """Return the directory of a sealed blob input."""
    src = in_path(name)
    meta = read_manifest(src)
    if meta["kind"] != "blob":
        raise TypeError(f"input '{name}' is a {meta['kind']}, not a blob")
    return src


# ---------- seal (for scripts that wrote files directly to $LUX_OUT_*) ----------

def seal(path: Union[str, Path]) -> Dict[str, Any]:
    """
    Seal a directory a non-SDK script wrote into. All .parquet -> parquet table,
    all .arrow/.feather -> arrow table, anything else -> blob.
    """
    path = Path(path)
    files = [p for p in path.rglob("*") if p.is_file() and p.name != MANIFEST]
    exts = {p.suffix for p in files}
    meta: Dict[str, Any] = {"kind": "blob"}
    if files and exts == {".parquet"}:
        import pyarrow.parquet as pq
        schema = pq.read_schema(files[0])
        meta = {"kind": "table", "format": "parquet",
                "rows": sum(pq.ParquetFile(f).metadata.num_rows for f in files),
                "schema": [{"name": f.name, "type": str(f.type)} for f in schema]}
    elif files and exts <= {".arrow", ".feather"}:
        import pyarrow as pa
        rows, schema = 0, None
        for f in files:
            with pa.memory_map(str(f)) as src:
                r = pa.ipc.open_file(src)
                schema = r.schema
                rows += sum(r.get_batch(i).num_rows for i in range(r.num_record_batches))
        meta = {"kind": "table", "format": "arrow", "rows": rows,
                "schema": [{"name": f.name, "type": str(f.type)} for f in schema]}
    meta["files"] = _file_list(path)
    _write_manifest(path, meta)
    return meta
