# Re-running and recovering
---

When a step fails you shouldn't have to run the whole pipeline again. catena can
cancel a run, retry it from the step that failed, run one step (or a few) against the
outputs of an earlier run, and retry a flaky step on its own inside the same Slurm job.

| You want to | Command |
| --- | --- |
| Stop a run | `catena cancel RUN` |
| Fix a failed step and carry on | `catena retry RUN` |
| Work on one step without re-running what comes before it | `catena run MANIFEST --only STEP --from-run latest` |
| Re-run a step and everything after it | `catena run MANIFEST --only STEP --downstream --from-run RUN` |
| Survive a step that sometimes fails | `retries:` and `timeout:` in the manifest |

`RUN` is a run id, a unique prefix of one, or `latest`.

## Cancel a run

```console
$ catena cancel latest
■ cancelled 3 job(s): clean, stats, report
```

Every job that hasn't finished is cancelled in Slurm: running, pending, and waiting on
a parent. The run ends as `CANCELLED`. The HTTP API does the same with
`POST /runs/{id}/cancel`.

## Retry from the failed step

![A retry runs what failed and everything after it; finished work is reused](images/diagrams/retry-light.svg#only-light)
![A retry runs what failed and everything after it; finished work is reused](images/diagrams/retry-dark.svg#only-dark)

Fix the script, then:

```console
$ catena retry 20261217-0102-ab12cd --wait
```

The retry is a **new run**. Every job that didn't complete (failed, timed out,
cancelled or skipped) runs again, with every job after it. Jobs that completed are
**not** submitted: they show as `REUSED`, and the jobs that read their outputs read
them in place, from the first run's folder. Nothing is copied.

- The manifest is read again as it is now, so fixes to scripts and options apply.
  If it has moved, give its new path with `--manifest`.
- The cluster profile and Lux root are the original run's.
- The new run records where it came from (`parent_run`), and each reused job records
  the run whose outputs it uses (`reused_from`). A retry of a retry still points at
  the run that actually wrote the data.
- If every job completed, there is nothing to retry and catena says so.
- Before deciding what to run, catena asks the cluster how each job of the run ended,
  so a job that finished while nobody was watching isn't run again. If any job is
  still pending or running, the retry is refused: wait for it (`catena status RUN
  --watch`) or cancel the run first, otherwise it would run twice.
- A run that `catena run` didn't finish submitting (its terminal closed, the machine
  went down, `kill -9`) can be retried too: the run and each job id are recorded as
  they're submitted. A job Slurm accepted in the moment before catena stopped is found
  by the tag catena puts in its Slurm comment (`catena:<run>:<job>`), while slurmctld
  still holds it (`MinJobAge`, 5 minutes by default).

Over the API: `POST /runs/{id}/retry` (409 while jobs are still pending or running). A run submitted as YAML text needs the text
again (`{"yaml": ...}`), since the server doesn't keep it.

## Run part of a manifest

The inner loop when you're developing one step: run only that step, with its inputs
taken from an earlier run.

```console
$ catena run pipeline.yml --only stats --from-run latest
```

- `--only` names the jobs to run, comma-separated.
- `--from-run` is the run whose outputs the other jobs provide: a run id, a prefix,
  or `latest` for the newest run **of this manifest**.
- `--downstream` also runs every job that depends on the ones you named.

catena checks before submitting anything. A job that `--only` needs must have
completed in the `--from-run` run, and on the cluster's own filesystem its outputs
must still be there. If not, it says which job to add to `--only`.

```console
$ catena run pipeline.yml --only report --from-run 20261217-0102-ab12cd
✖ run 20261217-0102-ab12cd has no outputs to reuse for: stats (FAILED); add them to --only to run them again
```

From Python:

```python
from catena import Manifest

Manifest("pipeline.yml", only=["stats"], from_run="latest").open()
```

## Automatic retries and timeouts

Some failures are transient: a busy license server, a network file system that
hiccups. `retries` runs the script again **inside the same Slurm job**, so it keeps its
allocation and doesn't queue again:

```yaml
jobs:
  - fetch:
      job_script: fetch.py
      retries: 2          # up to 2 more attempts
      retry_delay: 1m     # wait between attempts (default 30s)
      timeout: 20m        # stop an attempt after 20 minutes
      time_limit: 90      # Slurm's limit for the whole job, in minutes
      outputs: {raw: {kind: blob}}
```

| Option | Meaning |
| --- | --- |
| `retries` | How many more times to run the script after it fails (0–20, default 0) |
| `retry_delay` | Wait between attempts: seconds, or `30s`, `5m`, `1h` (default `30s`) |
| `timeout` | Stop one attempt after this long (`90s`, `30m`, `2h`, `1h30m`); it counts as failed, exit code 124 |
| `time_limit` | Slurm's own limit for the whole job, every attempt included |

Before each new attempt, the outputs the failed attempt started writing are removed,
so the next one starts clean. Each failed attempt adds an `attempt_failed` event
(attempt number and exit code), shown in the [job monitor](monitor.md), and a line in
the job's stderr:

```text
catena: attempt 1 of 3 failed (exit 1); retrying in 60s
```

Set these options on a job, or on a shared block with `job: *anchor` like any other
option. They don't retry a job that Slurm itself ended (node failure, out of memory,
`time_limit`): use `catena retry` for those.
