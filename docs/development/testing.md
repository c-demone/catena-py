# Testing
---

```console
$ pytest -q                 # whole suite, ~20 seconds
$ pytest tests/test_dag.py  # one file
$ pytest -k lux -x          # by name, stop at first failure
```

The suite needs every extra (`all`: Lux, `catena serve`, `catena monitor`) and pandas, which the [setup](index.md#setup) commands install. Without `serve` or `monitor` their tests are skipped, so a run that reports skips is incomplete. `pytest` finds the code through `pythonpath = ["src"]` in `pyproject.toml`, so it also works without installing.

## What's covered

| File | Covers |
| --- | --- |
| `test_dag.py` | `TaskDAG`: edges from dependencies and inputs, ordering, every validation error |
| `test_manifest.py` | manifest parsing: anchors and precedence, `!include`, `lux_root`, `plan()` without a cluster |
| `test_lux_sdk.py` | the `lux` package: Parquet/Arrow tables, streaming writes, blobs, atomic commits, `seal`, errors |
| `test_lux_contract.py` | `LUX_*` env vars and the bash job driver (sealing, missing outputs, exit codes) |
| `test_slurm_payload.py` | conversion to the slurmrestd v0.0.39+ request body: memory and time units, `{set, number}` values, flags, renamed fields |
| `test_slurmjob.py` | `SlurmJob`: request bodies per API version, command-only jobs, environment allowlist, module isolation, dependency strings, errors, monitoring, shebangs, no token in logs |
| `test_pipeline.py` | end to end: manifest → jobs → fake Slurm → Lux data on disk → run record; default log paths |
| `test_monitor.py` | run store, executors (parsing real Slurm 23.11 and 25.11 answers from `tests/data`), `Run` refresh/details/usage/events/logs, driver events, ssh file access, `show`/`events`/`logs`/`runs` |
| `test_serve.py` | `catena serve` with FastAPI's test client: auth, OpenAPI paths, manifests, run lifecycle, outputs and preview, server-sent events to the end, cancel, code-server sessions; graph round trip of the example |
| `test_monitor_tui.py` | `catena monitor` run headless (Textual pilot): rows, glyphs and state colours in both themes, keys, failed runs, a real background refresh, the graph view (boxes, edges, selection, enter), the job and node panels |
| `test_migrations.py` | schema migrations: a new store, a 0.8 store (`tests/data/store-0.8.sql`) upgraded in place, 0.8 still working on the migrated schema, `CATENA_MIGRATE` modes, a failed migration rolled back, replicas migrating at once, `catena migrate` |
| `test_cli.py` | every CLI command and its exit codes, including `catena check` against a mocked slurmrestd |

## The fake cluster

Most tests that touch `SlurmJob` use the `fake_cluster` fixture from `tests/conftest.py`. It gives each test:

- a temporary catena config with one profile, `test`, using API v0.0.40
- an `scontrol` on `PATH` that prints `SLURM_JWT=test-token`
- `requests.post/get/delete` in `catena.jobs.slurm` replaced by **`FakeSlurm`**, a minimal slurmrestd that:
    - assigns job ids from 100
    - **runs each submitted script immediately**, locally, with the environment from the request
    - honours `afterok`: if a parent didn't complete, the job stays `PENDING`
    - answers `GET job/{id}` in the v0.0.39+ shape (`"job_state": ["COMPLETED"]`)
    - marks jobs `CANCELLED` on `DELETE`
- `RUNS_DIR` pointed at a temporary directory

Because catena submits in topological order, running each job at submit time is enough to exercise real dependency behaviour, the job driver, and Lux data hand-off between real processes.

`fake_cluster.requests` holds every request body sent, and `fake_cluster.jobs[<id>]` holds each job's state, return code, stdout and stderr – useful when a test fails:

```python
print({j['name']: j.get('stderr') for j in fake_cluster.jobs.values()})
```

An autouse fixture, `clean_state`, resets `SlurmJob`'s class-level token cache, removes `LUX_*` variables and clears the manifest context between tests.

## Writing a test

A typical end-to-end test writes scripts and a manifest into `tmp_path`, then runs it:

```python
from catena import Manifest
from conftest import write_manifest


def test_two_step(fake_cluster, tmp_path):
    (tmp_path / "a.sh").write_text('#!/bin/bash\nmkdir -p "$LUX_OUT_X"; echo 1 > "$LUX_OUT_X/f"\n')
    (tmp_path / "b.sh").write_text('#!/bin/bash\ncat "$LUX_IN_X/f"\n')
    path = write_manifest(tmp_path, fake_cluster.config, """
jobs:
  - a:
      job_script: a.sh
      outputs: {x: {kind: blob}}
  - b:
      job_script: b.sh
      inputs: {x: a.x}
""")
    manifest = Manifest(str(path), _submit=False).open()
    manifest.submit()
    assert manifest.jobs.wait(poll_time=0) == {"a": "COMPLETED", "b": "COMPLETED"}
```

`write_manifest` adds the `version`, `cluster_profile`, `catena_config` and a `lux_root` inside `tmp_path`.

Tips:

- Use `poll_time=0` (or `--poll 0` for the CLI) so waits don't sleep.
- For CLI tests, use the `out` fixture in `test_cli.py`; it swaps the rich console for one that writes to a buffer at a fixed width.
- Python job scripts run with the test interpreter (the fixture puts a `python` link to it on `PATH`), so they can `import lux`.
- Tests must not need a real cluster, network access or environment modules.

## Continuous integration

`.github/workflows/ci.yml` runs `pytest -q` on Python 3.10, 3.12, 3.13 and 3.14 for every push to `main` or a `v*` branch and for every pull request, runs it again on Postgres (the `postgres` job), checks the package builds, and runs the example pipeline on the [test cluster](test-cluster.md). A PR should be green before it's merged. See [Releasing](releasing.md#what-the-workflows-do) for all workflows.

### On Postgres

Team servers keep runs in Postgres through catena-enterprise's `PostgresStore`, so the `postgres` job runs the whole suite there too. With `CATENA_TEST_POSTGRES` set to a `postgresql://` URL, every test that opens the run store with `open_store()` uses that database, emptied before each test; tests that make a `RunStore(path)` themselves still test SQLite. `schema_migrations` is left as it is, so the schema stays migrated. Mark a test that only applies to SQLite with `@pytest.mark.sqlite_only`.

To run it yourself, with catena-enterprise installed next to catena and a throwaway database:

    $ docker run -d --rm -p 5432:5432 -e POSTGRES_USER=catena -e POSTGRES_PASSWORD=catena postgres:16-alpine
    $ pip install ../catena-enterprise
    $ CATENA_TEST_POSTGRES=postgresql://catena:catena@127.0.0.1:5432/catena pytest -q

catena-enterprise is private, so the job checks it out with `CATENA_ENTERPRISE_TOKEN`, a read-only fine-grained token in the repository's Actions secrets. Where that secret isn't available, as on a pull request from a fork, the job skips with a notice. Read rows by column name in store code (`row['name']`, `dict(row)`): Postgres rows are dicts, and a positional `row[0]` passes on SQLite only.

## Testing against a real cluster

The unit tests can't check that your cluster's slurmrestd accepts the request bodies. Before a release, on a login node:

```console
$ catena plan examples/3_lux_pipeline/pipeline.yml
$ catena run examples/3_lux_pipeline/pipeline.yml --wait --log-level DEBUG
$ catena lux inspect <lux_root>/<run id>/model/fit
```

Edit `cluster_profile`, `lux_root` and `env_modules` in the example to match the cluster first.


## Against a real Slurm

The unit tests never need a cluster. To check catena against a real slurmrestd, use the [test cluster](test-cluster.md): it runs `catena check` and the example pipeline in one command.

## The test plan's harness

The [test plan booklet](https://github.com/c-demone/catena-py/tree/main/papers/testplan) measures catena against a bare `sbatch` loop, Snakemake and Nextflow, and checks it under failure. `catena-bench`, in `bench/`, is the harness its lab procedures use: it generates seeded pipelines in every tool's format, runs each tool in turn with an empty queue, records every measurement and the scheduler's counters, and judges the plan's pass rules. It is its own package, not part of catena's:

    $ pip install -e bench
    $ RUN=$(catena-bench env --exp E2 --tier change)
    $ catena-bench run E2 --out $RUN --prepare --reps 2
    $ catena-bench check E2 $RUN

Run it where `sbatch` works: inside the [test cluster](test-cluster.md) for the change tier. CI does that in the `slurm` jobs, with two repetitions, and keeps the results as an artifact: E2's submit and floor steps (reported, not enforced, since speed on a shared runner varies), and E1's fault run and E4's retry loop, which fail the job if a rule fails. The harness's own tests (`pytest bench/tests`, the `bench` job) need no Slurm. See [bench/README.md](https://github.com/c-demone/catena-py/tree/main/bench) for the experiment files, the result format and the verdicts.
