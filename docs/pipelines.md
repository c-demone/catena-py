# Pipelines (DAGs)
---

A manifest becomes a **directed acyclic graph** of jobs. catena builds the graph, checks it, and submits jobs in topological order so that each job's Slurm `--dependency` can name the real job ids of its parents.

![afterok waits for success; afterany runs whatever happened](images/diagrams/dependencies-light.svg#only-light)
![afterok waits for success; afterany runs whatever happened](images/diagrams/dependencies-dark.svg#only-dark)

catena submits `extract` first, then `load` with `--dependency=afterok:100`, then `cleanup` with `--dependency=afterany:100:101`.

## Two ways to add an edge

### 1. Explicit dependencies

Any [Slurm dependency type](https://slurm.schedmd.com/sbatch.html#OPT_dependency) can be used:

```yaml
jobs:
  - extract:
      job_script: extract.py
  - load:
      job_script: load.sh
      dependencies:
        afterok: extract          # a name or a list of names
  - cleanup:
      job_script: cleanup.sh
      dependencies:
        afterany: [extract, load] # runs whether they succeed or fail
  - nightly:
      job_script: nightly.sh
      dependencies:
        singleton: []             # one job of this name/user at a time
```

| type | starts when the parent… |
| --- | --- |
| `after` | has started |
| `afterany` | has finished (any exit code) |
| `afterok` | finished with exit code 0 |
| `afternotok` | finished with a non-zero exit code |
| `singleton` | (no parent) – no other job with the same name and user is running |

### 2. Data inputs (Lux)

Declaring that a job reads another job's output adds an `afterok` edge automatically:

```yaml
jobs:
  - clean:
      job_script: clean.py
      outputs:
        rates: {kind: table}
  - model:
      job_script: model.R
      inputs:
        rates: clean.rates        # <job>.<output>
```

See [Lux](lux.md) for how the data itself moves.

## Validation

`catena plan` (or `Manifest(...).plan()`) checks the graph without contacting the cluster. A manifest is rejected when:

- a dependency or input names a job that doesn't exist
- an input names an output the producer doesn't declare
- a job depends on itself, or two jobs share a name
- the same pair of jobs is linked with two different dependency types
- the graph has a cycle (the cycle is printed)

```console
$ catena plan pipeline.yml
  #   job      script             after             inputs               outputs
 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  1   clean    scripts/clean.py   —                 —                    rates
  2   model    scripts/model.R    clean (afterok)   rates ← clean.rates  fit
✔ 2 jobs, 1 dependencies, no cycles · lux root /shared/lux
```

## Failure handling

Slurm leaves a job whose `afterok` parent failed in `PENDING` forever. When you wait on a run (`catena run --wait`, `catena status --watch` or `Jobs.wait()`), catena cancels such jobs and reports them as `SKIPPED`, so a run always reaches a final state.

A job that declares an output but exits without writing it fails with exit code 3, so its children never start on missing data.

## Runs

Every submission gets a run id (e.g. `20261129-130512-a1b2c3`). The run is recorded in `~/.catena/runs/<run-id>.json` with each job's Slurm id and parents, and Lux data for the run lives under `<lux_root>/<run-id>/`.

```console
$ catena runs
$ catena status 20261129-130512-a1b2c3 --watch
```
