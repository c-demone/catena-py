<p align="center">
  <img src='static/catena-logo.svg' width=420px/>
</p>

<p align="center">
<a href="https://github.com/c-demone/catena-py/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/c-demone/catena-py/actions/workflows/ci.yml/badge.svg?branch=main"></a>
<a href="https://c-demone.github.io/catena-py/"><img alt="Docs" src="https://github.com/c-demone/catena-py/actions/workflows/docs.yml/badge.svg?branch=main"></a>
<a href="https://github.com/c-demone/catena-py/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/c-demone/catena-py?include_prereleases&sort=semver"></a>
<img alt="Python" src="https://img.shields.io/badge/python-3.10%20%E2%80%93%203.14-3776ab">
<img alt="Slurm" src="https://img.shields.io/badge/slurmrestd-v0.0.39%2B-0b7285">
<a href="LICENSING.md"><img alt="License" src="https://img.shields.io/badge/license-AGPL--3.0%20%2B%20commercial-c0392b"></a>
</p>

# catena

**Language-agnostic DAGs of Slurm jobs, defined in YAML, with data handed between tasks in any language.**

catena submits scripts in any language (Python, R, Julia, MATLAB, bash, compiled binaries…) to a Slurm cluster through the Slurm REST API (`slurmrestd`). Jobs are described in a YAML *job manifest*; dependencies between them become native Slurm dependencies, and data flows between tasks through **Lux**, a simple on-disk format every language can read.

📚 Documentation: <https://c-demone.github.io/catena-py/>

## Features

- **Job manifests** – YAML with reusable option blocks (`&anchors`) and `!include` for large projects
- **DAGs on Slurm** – `dependencies:` (any Slurm type) and Lux `inputs:` build the graph; jobs are submitted in topological order with real `--dependency` job ids; cycles and bad references fail before anything is submitted
- **Lux data hand-off** – tasks declare `outputs:` and `inputs:`; tables are Parquet/Arrow and anything else is a blob; works with or without an SDK
- **Run tracking** – runs are recorded in `~/.catena/runs/`; `catena status --watch` follows them; jobs whose parent failed are cancelled and reported as `SKIPPED`
- **Rich CLI** – `plan`, `run`, `status`, `runs`, `lux inspect`
- **Safe by default** – only an allowlist of environment variables is forwarded to jobs; JWTs are never logged

## Quickstart

```console
$ pip install "catena[all] @ git+https://github.com/c-demone/catena-py@v0.6.0"
```

Describe your cluster in `~/.catena/conf.yml`:

```yaml
version: 1.0
clusters:
  my_cluster:
    backend: slurm
    api_host: slurm-head.example.com
    api_port: '6820'
    api_version: '0.0.40'     # match your slurmrestd
```

Write a pipeline:

```yaml
# pipeline.yml
version: 1.0
cluster_profile: my_cluster
lux_root: /shared/lux          # shared filesystem visible to all nodes

jobs:
  - clean:
      job_script: scripts/clean.py
      outputs: {rates: {kind: table}}
  - model:
      job_script: scripts/model.R
      inputs: {rates: clean.rates}       # also makes model wait for clean (afterok)
      outputs: {fit: {kind: table}}
```

Then:

```console
$ catena plan pipeline.yml            # validate + show the DAG, no cluster needed
$ catena run pipeline.yml --wait      # submit and watch
$ catena status <run-id> --watch      # follow a run later
```

Inside the tasks, use the SDK or plain Arrow:

```python
import lux                                   # Python
lux.put_table("rates", df)                   # polars / pandas / pyarrow
```

```r
rates <- arrow::open_dataset(Sys.getenv("LUX_IN_RATES"))   # R, no SDK
```

A full Python → R → bash example lives in [`examples/3_lux_pipeline`](examples/3_lux_pipeline).

## Python API

```python
from catena import Manifest

manifest = Manifest("pipeline.yml").open()   # build + submit in dependency order
print(manifest.jobs.wait())                  # {'clean': 'COMPLETED', 'model': 'COMPLETED'}
```

## Development

```console
$ pip install -e ".[all]" pytest pandas httpx   # or: poetry install --with dev -E all
$ pytest -q
```

The test suite includes a fake `slurmrestd` that runs submitted jobs locally, so the whole pipeline – submission order, dependencies, the Lux job driver and data hand-off – is tested without a cluster.

To try catena against a real Slurm on your laptop, start the one-container test cluster in [`dev/slurm`](dev/slurm/README.md) (2 CPUs, 2 GB); [Try it on your laptop](https://c-demone.github.io/catena-py/try-it/) walks through it:

```console
$ cd dev/slurm && docker compose up -d --build
$ docker compose exec -u catena slurm bash -l /data/dev/slurm/run-example.sh
```

The [roadmap](docs/roadmap.md) lists what comes next. The [development guide](https://c-demone.github.io/catena-py/development/) covers setup, the code layout, testing, building and publishing the docs, and the release process.

## Project layout

| Path | What |
| --- | --- |
| `src/catena/jobs` | `SlurmJob`, `Jobs`, `Manifest`, `TaskDAG` |
| `src/catena/models` | pydantic models for manifests, sbatch options, config |
| `src/catena/lib/lux.py` | catena's side of the Lux contract (env vars, job driver) |
| `src/lux` | Python reference implementation of the Lux v1 spec |
| `dev/slurm` | one-container Slurm test cluster (Docker) |
| `static/` | logo, icon and the Electron loading screen for the upcoming UI |

See [CHANGELOG.md](CHANGELOG.md) for release notes.

## License

catena is open source under the [AGPL-3.0](LICENSE), with the parts that run inside your jobs (the `lux` package, the job driver) and the examples under [Apache-2.0](LICENSE-APACHE), so your own pipelines are never affected. A commercial license is available for organisations that can't use the AGPL. [LICENSING.md](LICENSING.md) explains what this means in plain words; contributions are welcome under a [CLA](CONTRIBUTING.md).
