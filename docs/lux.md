# Lux – data between tasks
---

Lux is how catena tasks hand data to each other, whatever language they're written in. It is deliberately simple: **a directory of standard files plus a small JSON manifest, on a filesystem every node can see.** There is no server, so tasks don't need to run at the same time – which suits Slurm, where an `afterok` child only starts after its parent has finished.

!!! note "Lux Local and Lux Fabric"
    What this page describes is **Lux Local**: built into catena, no daemon, nothing to install on the cluster beyond `pyarrow` where a job reads or writes tables. It covers a single site completely. **Lux Fabric**, the Rust Lux (planned), is an optional backend for multi-site work, cloud bursting and large data; it uses the same manifests, `LUX_*` variables and on-disk format, so pipelines move between the two unchanged. Jobs that declare no `inputs` or `outputs` don't use Lux at all.

```mermaid
flowchart LR
    subgraph clean [clean · Python]
      W[lux.put_table] 
    end
    subgraph fs [shared filesystem · lux_root/run_id]
      D[(clean/rates/<br/>_lux.json<br/>part-0.parquet)]
    end
    subgraph model [model · R]
      R[arrow::open_dataset]
    end
    W -- LUX_OUT_RATES --> D
    D -- LUX_IN_RATES --> R
```

## Declaring data in a manifest

```yaml
lux_root: /shared/lux        # default: $LUX_ROOT, else ~/lux

jobs:
  - clean:
      job_script: clean.py
      outputs:
        rates: {kind: table}               # format: parquet (default) or arrow
  - train:
      job_script: train.jl
      inputs:
        rates: clean.rates
      outputs:
        model: {kind: blob}
```

## What a task sees

catena sets these environment variables for every task:

| variable | value |
| --- | --- |
| `LUX_ROOT` | the manifest's `lux_root` |
| `LUX_RUN` | the run id |
| `LUX_TASK` | the job name |
| `LUX_IN_<NAME>` | `<root>/<run>/<producer>/<output>` for each input |
| `LUX_OUT_<NAME>` | `<root>/<run>/<task>/<name>` for each output |

Names are upper-cased: an input called `rates` is `LUX_IN_RATES`.

## Writing outputs

**With the Python SDK** (`pip install "catena[lux]"`):

```python
import lux

lux.put_table("rates", df)                    # pyarrow Table/RecordBatchReader, polars, pandas
lux.put_table("big", reader, format="arrow")  # stream batches larger than memory

with lux.blob_dir("model") as d:              # any files
    torch.save(model, d / "model.pt")

lux.put_blob("report", "report.pdf")          # copy (or move=True) existing files
```

**Without an SDK**, write ordinary files into `$LUX_OUT_<NAME>`. catena runs every task that declares outputs inside a small bash driver; after the script exits successfully, the driver *seals* each output that the script didn't seal itself:

- only `.parquet` files → a Parquet table
- only `.arrow` / `.feather` files → an Arrow table
- anything else → a blob

```r
out <- Sys.getenv("LUX_OUT_FIT")
dir.create(out, recursive = TRUE)
arrow::write_parquet(coefs, file.path(out, "coefficients.parquet"))
```

If a declared output is missing when the script exits, the job fails (exit code 3).

## Reading inputs

```python
rates = lux.get_table("rates")                 # pyarrow.dataset.Dataset (lazy)
rates = lux.get_table("rates", to="polars")    # polars.LazyFrame
model_dir = lux.get_blob("model")              # pathlib.Path
```

Any Arrow/Parquet reader works directly on the directory, because files starting with `_` are ignored by default:

=== "R"
    ```r
    rates <- arrow::open_dataset(Sys.getenv("LUX_IN_RATES"))
    ```
=== "Julia"
    ```julia
    using Parquet2
    rates = Parquet2.Dataset(ENV["LUX_IN_RATES"])
    ```
=== "MATLAB"
    ```matlab
    ds = parquetDatastore(getenv("LUX_IN_RATES"));
    rates = readall(ds);
    ```
=== "Spark"
    ```python
    spark.read.parquet(os.environ["LUX_IN_RATES"])
    ```

## The Lux v1 on-disk format

```
<lux_root>/<run_id>/<task>/<output>/
├── _lux.json          # written last: its presence means "complete"
├── part-0.parquet     # table data (or data.arrow, or any blob files)
└── part-1.parquet
```

`_lux.json`:

```json
{
  "lux": 1,
  "created": "2026-11-29T13:05:12-0500",
  "producer": {"task": "clean", "run": "20261129-130512-a1b2c3",
               "slurm_job_id": "4211", "host": "hpc-node-07"},
  "kind": "table",
  "format": "parquet",
  "rows": 1000,
  "schema": [{"name": "day", "type": "int64"}, {"name": "rate", "type": "double"}],
  "files": [{"path": "part-0.parquet", "bytes": 10422}]
}
```

Rules every implementation follows:

1. **Atomic commit.** Write into a hidden sibling directory (`.<output>.tmp-<pid>`), write `_lux.json` last, then rename into place. Readers treat a directory without `_lux.json` as not ready.
2. **Kinds.** `table` (with `format`, `rows`, `schema`) or `blob`.
3. **Formats.** Tables are Parquet (zstd, split across files of up to 10M rows by default) or Arrow IPC (best for fast, memory-mapped reads).
4. **Files are listed** in the manifest; readers open exactly those files.

## CLI

```console
$ catena lux inspect /shared/lux/<run>/clean/rates
$ catena lux seal ./some/dir            # also: python -m lux seal ./some/dir
```
