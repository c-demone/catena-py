# Job monitor
---

Everything catena knows about a run is kept in the **run store**, a SQLite file at
`~/.catena/catena.db` (`$CATENA_HOME/catena.db` if set). It holds every run, every
job and every **event**: what catena did, every state change it saw, and what the
job driver reported from inside each job. The CLI below, the Python API and later
the UI all read the same store.

## `catena monitor`

The interactive terminal monitor: one run, live. Jobs with their states and a
timeline; for the selected job its details, logs and events.

```console
$ pip install "catena[monitor] @ git+https://github.com/c-demone/catena-py@v0.5.0"
$ catena monitor              # the latest run; or a run id / prefix
```

![catena monitor](images/monitor-dark.svg)

| key | |
| --- | --- |
| ↑ ↓ | select a job |
| `d` `l` `v` | details, logs, events |
| `e` | switch the log between stdout and stderr |
| `r` | refresh now (it also refreshes every `--poll` seconds, default 5) |
| `c` | cancel the run (asks first) |
| `t` | light or dark theme |
| `q` | quit |

Colours and glyphs follow the Catena Design System: ○ pending, ◐ running, ✓ completed,
× failed, ⊘ cancelled, – skipped, each in its state colour; cyan for what's live,
navy for structure. The light theme:

![catena monitor, light](images/monitor-light.svg)

## Commands

```console
$ catena runs                    # recent runs, their status and progress
$ catena show latest             # timeline, nodes, exit codes, CPU time, memory
$ catena events latest           # everything that happened, in order
$ catena logs latest clean       # a job's stdout (--err for stderr, -f to follow)
```

A run can be named by its full id, an unambiguous prefix (`2026120` works when
only one run starts that way) or `latest`.

## `catena show`

```text
╭──────────────────────────────────────────────────────────────────────╮
│ run v4a · COMPLETED · cluster dev                                    │
│ submitted 2026-12-04 01:32:14 · finished 2026-12-04 01:32:19 · took 4s│
│ manifest /data/dev/slurm/example/pipeline.yml                        │
│ data /home/catena/lux/v4a                                            │
╰──────────────────────────────────────────────────────────────────────╯
timeline
  job      state       node    queued   ran   exit   cpu   peak mem
 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  clean    COMPLETED   slurm       1s    0s      0    0s          —   █
  stats    COMPLETED   slurm       3s    0s      0    0s          —        █
  report   COMPLETED   slurm       4s    0s      0    0s          —           █
cpu time, all jobs: 1s
```

*queued* is the time between submission and start (including waiting for parents),
*ran* the time on the node. The bars place each job on the run's timeline.
**cpu** and **peak mem** come from Slurm accounting and appear once slurmdbd has
the job, usually a few seconds after it ends. Clusters without slurmdbd show `—`.

## `catena events`

```text
  time           job     event           from     details
 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  01:32:14.973   stats   job_submitted   catena   job_id=6
  01:32:14.991   stats   state_changed   catena   — → PENDING
  01:32:17.027   stats   state_changed   catena   PENDING → RUNNING
  01:32:17.030   stats   started         driver   host=slurm, slurm_job_id=6
  01:32:17.332   stats   script_exited   driver   exit_code=0, seconds=0.272
  01:32:17.350   stats   output_sealed   driver   output=summary, rows=1, bytes=1277
  01:32:17.359   stats   finished        driver   exit_code=0
  01:32:19.049   stats   state_changed   catena   RUNNING → COMPLETED
  01:32:19.062   stats   details         catena   exit_code=0, nodes=slurm, source=scheduler
```

`--job NAME` shows one job, `--json` prints one JSON object per line for scripts.

| event | from | when |
| --- | --- | --- |
| `run_submitted`, `job_submitted` | catena | the run is submitted |
| `state_changed` | catena | catena sees a new state (while it watches, or on `status`/`show`) |
| `details` | catena | catena stores a finished job's details |
| `run_finished` | catena | every job has finished; `status` is `COMPLETED` or `FAILED` |
| `started` | driver | the job starts on its node (`host`, `slurm_job_id`) |
| `modules_loaded`, `modules_failed` | driver | after `module load` |
| `script_exited` | driver | your script ended (`exit_code`, `seconds`) |
| `output_sealed`, `output_missing` | driver | each declared Lux output (`rows`, `bytes`) |
| `finished` | driver | the job's final exit code |

Driver events carry the time on the compute node; catena's events the time catena
noticed. The job driver writes its events to
`<lux_root>/<run>/_catena/events/<job>.jsonl` and catena reads them in when it
refreshes the run.

## `catena logs`

Prints a job's stdout, or stderr with `--err`. `--follow` (`-f`) keeps printing
new output until the job ends. catena finds the file from the job's details, with
Slurm's `%j` / `%x` filled in.

## How it stays up to date

catena asks the cluster when you look: `run --wait`, `status`, `show`, `events`
and `logs --follow` each refresh the run (states, details of jobs that finished,
resource use, driver events) and record what changed. Nothing runs in the
background. A run that nobody looks at is brought up to date the next time
someone does.

When a job finishes catena keeps its details, because slurmctld forgets
finished jobs after a few minutes (`MinJobAge`, 5 minutes by default). After that
catena asks Slurm accounting instead, if the cluster has slurmdbd.

## Remote runs

For runs from outside the cluster ([remote execution](remote.md)), states,
details and resource use come through slurmrestd as usual. **Logs and driver
events are files on the cluster**: catena reads them over ssh when the profile has
`ssh_files` (or `ssh_tunnel`), and says how to enable it otherwise:

```yaml
clusters:
  hpc:
    # ...
    work_dir: /home/chris/catena
    ssh_files: chris@login.example.org   # read logs and events over ssh
```

## Python

```python
from catena.runs import Run

run = Run.load("latest")
run.refresh()                         # ask the cluster once, record what changed
print(run.status)                     # RUNNING, COMPLETED or FAILED
for row in run.timeline():
    print(row["job"], row["state"], row["run_seconds"], row["cpu_seconds"])

clean = run.job("clean")
print(clean.details())                # JobDetails: times, node, exit code, usage
print(clean.logs())                   # stdout ('err' for stderr)
for event in run.events("clean"):
    print(event["ts"], event["kind"], event["data"])

run.wait(poll=10)                     # refresh until every job has finished
```

A `Manifest` gives you its run after submitting: `manifest.run`.

## Older runs

Runs recorded by v0.1–v0.3 (`~/.catena/runs/*.json`) are imported into the store
the first time v0.4 opens it. Their state shows as *not checked* until you run
`catena status` or `catena show` on them.
