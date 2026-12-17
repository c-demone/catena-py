# Parameter sweeps (job arrays)
---

To run the same script many times with different settings, such as a grid of
hyperparameters, seeds or input files, make the job a **Slurm job array**. catena
submits one array, gives each task its own parameters and collects every task's
output into one Lux output that the next job reads as a single table.

![A sweep is one job array: each task gets its parameters and writes its part](images/diagrams/array-light.svg#only-light)
![A sweep is one job array: each task gets its parameters and writes its part](images/diagrams/array-dark.svg#only-dark)

```yaml
jobs:
  - sweep:
      job_script: train.py
      array:
        lr: [0.1, 0.01]
        layers: [2, 4]
      array_parallel: 2          # at most two tasks at once
      outputs: {scores: {kind: table}}

  - best:
      job_script: best.py
      inputs: {scores: sweep.scores}   # all four tasks' rows
```

## What `array:` accepts

| `array:` | Tasks |
| --- | --- |
| `8` | 8 tasks, numbered 0 to 7 |
| `"1-20:2"`, `"1,3,5-7"` | Slurm's own `--array` syntax |
| `{lr: [0.1, 0.01], seed: [1, 2, 3]}` | every combination: 6 tasks |
| `[{lr: 0.1, seed: 1}, {lr: 0.01, seed: 7}]` | exactly these combinations: 2 tasks |

`array_parallel: N` lets at most N tasks run at once (Slurm's `--array=…%N`). An
array can have up to 10,000 tasks, but your cluster's `MaxArraySize` (1001 by
default) may set a lower limit.

## What each task sees

| Variable | Value |
| --- | --- |
| `CATENA_ARRAY_INDEX` | this task's number (`SLURM_ARRAY_TASK_ID`) |
| `CATENA_ARRAY_COUNT` | how many tasks the array has |
| `CATENA_PARAM_<NAME>` | for a sweep, this task's value of each parameter (`CATENA_PARAM_LR=0.01`) |
| `CATENA_PARAMS` | all of this task's parameters as JSON: `{"lr": 0.01, "layers": 4}` |

Booleans arrive as `true` / `false`. Parameter names must be valid variable names
(letters, digits and `_`).

=== "Python"

    ```python
    import json, os
    import lux

    p = json.loads(os.environ["CATENA_PARAMS"])
    score = train(lr=p["lr"], layers=p["layers"])
    lux.put_table("scores", {"lr": [p["lr"]], "layers": [p["layers"]], "score": [score]})
    ```

=== "R"

    ```r
    lr <- as.numeric(Sys.getenv("CATENA_PARAM_LR"))
    layers <- as.integer(Sys.getenv("CATENA_PARAM_LAYERS"))
    ```

=== "bash"

    ```bash
    echo "task $CATENA_ARRAY_INDEX of $CATENA_ARRAY_COUNT: lr=$CATENA_PARAM_LR"
    ```

## Outputs

Each task writes its outputs as usual (`lux.put_table("scores", …)`, or files in
`$LUX_OUT_SCORES`). For an array, `LUX_OUT_SCORES` points at the task's own part,
`scores/task-<index>/`, so tasks never write over each other. Each task seals its
part, and the last task to finish seals the whole output. The job that reads
`sweep.scores` then gets every task's rows as one table, or every task's files for
a blob.

If any task fails, the array fails. Its children are skipped, and nothing reads an
output with a part missing.

## Watching an array

The array is one node in the pipeline. Its state combines its tasks' states:
`RUNNING` while any task runs, `COMPLETED` when all completed, and `FAILED` (or
`TIMEOUT`, …) when any did not.

```console
$ catena status latest
 job     slurm id   after          state
 sweep        412                  RUNNING 2/4 tasks · 2 running
 best         413   afterok sweep  PENDING
```

- `catena show RUN` adds a table of the tasks: state, exit code, node, run time and
  parameters.
- `catena logs RUN sweep --task 3` shows one task's log. Without `--task` you get the
  first task that failed, or task 0 if none failed. Logs are named
  `<job>-<array id>_<task>.out`.
- The [job monitor](monitor.md) shows `2/4 tasks` in the job's box. Over the HTTP API,
  the run's graph has `array: {count, tasks}` on the node, job details list
  `array_tasks`, and the log endpoints take `?task=N`.

Retrying works on the whole array: `catena retry` runs every task again.
[Retries and timeouts](operations.md#automatic-retries-and-timeouts) apply to each
task on its own: a task that fails retries without affecting the others.
