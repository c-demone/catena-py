# catena-bench

The catena test plan (`papers/testplan`) as code. The booklet's lab procedures call
`catena-bench …`; this is that program. It generates seeded pipelines, runs catena and
the tools it is compared with in turn on the same cluster, records every measurement
and the scheduler's counters, and judges the plan's pass rules.

```console
$ pip install -e bench                       # add [parquet] for `collect`
$ RUN=$(catena-bench env --exp E2 --tier change)
$ catena-bench run E2 --out $RUN --prepare   # generate the pipelines, then every step
$ catena-bench check E2 $RUN                 # summary.md: every rule and its verdict
```

It has E1 (faults during submission), E2 (submitting, with and without background load,
and watching) and E5 (job arrays and sweeps). Each other experiment's Linear issue adds
its experiment file and the commands it needs; a command the booklet names that isn't
written yet says which issue brings it.

## Contents

1. [What's here](#whats-here)
2. [Where it runs](#where-it-runs)
3. [How a run works](#how-a-run-works)
4. [Experiment files](#experiment-files)
5. [Generated pipelines](#generated-pipelines)
6. [Arrays (E5)](#arrays-e5)
7. [Retries, reuse and snapshots (E4)](#retries-reuse-and-snapshots-e4)
8. [The Lux hand-off (E3)](#the-lux-hand-off-e3)
9. [The API and streams (E6)](#the-api-and-streams-e6)
10. [A team server losing a replica (E7)](#a-team-server-losing-a-replica-e7)
11. [Insights and tuning (E10)](#insights-and-tuning-e10)
12. [Watching (E2)](#watching-e2)
13. [Faults (E1)](#faults-e1)
14. [Result format](#result-format)
15. [Verdicts and statistics](#verdicts-and-statistics)
16. [Testing the harness](#testing-the-harness)
17. [What it never does](#what-it-never-does)

## What's here

| Path | What it is |
| --- | --- |
| `catena_bench/cli.py` | The commands. Start here. |
| `catena_bench/runner.py` | How a step runs: settings, warm-ups, interleaving, measuring, cleaning up. |
| `catena_bench/gen.py` | Seeded DAGs, written for catena, `sbatch`, Snakemake and Nextflow. |
| `catena_bench/probes.py` | E5's timings of `catena show` and the API, and the task-by-task state check. |
| `catena_bench/faults.py` | E1's faults, and the proxy that breaks one slurmrestd answer on purpose. |
| `catena_bench/slurm.py` | What the harness asks Slurm directly (`sacct`, `squeue`, `sdiag`, `scontrol`). |
| `catena_bench/env.py` | Results folders and `manifest.json`. |
| `catena_bench/check.py`, `stats.py` | Pass rules, medians, p95 and bootstrap intervals. |
| `catena_bench/collect.py` | `samples.jsonl` to `samples.parquet`. |
| `experiments/` | `lab.toml` (each tier's cluster and paths), `tools.toml` (each tool's commands), `eNN.toml` (one per experiment). |
| `tests/` | The harness's own tests, with a fake Slurm. |

It is written in Python with no dependency beyond the standard library (and `tomli` on
Python 3.10), because it runs on cluster login nodes and in the dev container, next to
catena. The design follows the LUX bench (lux-data-fabric `bench/`): data-driven
experiment files, A, B ordering, one JSON line per measurement, the same verdicts. The
LUX bench's runner is Rust because LUX is; catena is Python, so this one is too.

## Where it runs

On a machine where `sbatch` works and catena is installed, as an ordinary user. The tier
says which lab (booklet section 3):

| Tier | Cluster | How |
| --- | --- | --- |
| `change` | the one-container cluster in `dev/slurm` | `docker compose exec -u catena slurm catena-bench …`, after `pip install -e /data/bench` in the container (CI does this) |
| `nightly` | the home lab: four nodes, and 64 simulated ones | on the controller, with `lab` and `sim` set up as in the booklet's Appendix A |
| `cloud` | the CycleCloud run of Appendix A | paid: see [What it never does](#what-it-never-does) |

`lab.toml` holds each tier's catena cluster profile, partition and paths. The `work`
and `data` paths must be on a file system the compute nodes see. Override any value for
one run with `--set name=value`.

## How a run works

`catena-bench run E2 --out $RUN` runs every step of E2 that belongs to the run's tier:

1. **Requirements.** A step or tool can need a command (`cmd:snakemake`), a variable
   (`env:NAME`) or a path. What's missing is written down as a skip with the reason, so
   `check` says "no data: snakemake is not on PATH" instead of leaving a gap.
2. **Settings.** Every combination of the step's `matrix` (for E2, each DAG shape). A
   matrix key given on the command line runs only that value: `--shape chain:50`.
3. **Repetitions.** `warmup` throw-away runs, then `reps` measured ones. Each repetition
   runs every tool once, in the listed order: A, B, A, B, so a busy controller hits all
   tools alike.
4. **One run.** The harness waits until this user's queue is empty, sleeps to the next
   whole second (sacct's times are to the second), copies the shape's folder with a new
   job-name token, and starts the tool in its own process group.
5. **Measuring.** `measure = "accepted"` counts this user's jobs submitted since the run
   began, in `sacct` and `squeue`, until the pipeline's job count is reached. A tool that
   exits once it has submitted (the `sbatch` loop, `catena run`) is timed to its exit; one
   that keeps running (Snakemake, Nextflow) to the moment its last job is in. Then the tool
   is stopped and the jobs of that run are cancelled. `measure = "wall"` times the command itself.
6. **Writing.** One line per measurement goes to `samples.jsonl` at once, and the
   tool's output to `logs/<step>/<tool>-<setting>-<rep>.log`. A failed run (a tool that
   exits early, a timeout) is recorded with its reason and doesn't stop the step.

`--dry-run` prints every command and runs nothing; `--step`, `--tools` and `--reps`
narrow a run; unknown `--name value` options become template values, so the booklet's
commands work as written.

## Experiment files

```toml
id = "E2"
title = "What catena adds, and what the scheduler pays"
tiers = ["change", "nightly", "cloud"]
seed = 2

[[data]]                       # what --prepare generates, once
name = "dags"
gen = "dag"
out = "{data}/e2"
args = { shape = { change = "chain:10,wide:50", nightly = "chain:50,wide:1000" } }

[[steps]]
id = "submit"
tools = ["sbatch", "catena", "snakemake", "nextflow"]
measure = "accepted"
matrix = { shape = { change = ["chain:10", "wide:50"], nightly = ["chain:50", "wide:1000"] } }
vars = { dag = "{data}/e2/{shape_dir}" }
reps = { change = 3, nightly = 5 }

[[rules]]
id = "E2.1"
status = "proposed"
text = "Submission within 25% of the sbatch loop at every shape"
kind = "ratio"
step = "submit"
metric = "accepted_s"
subject = "catena"
against = "sbatch"
bar = 1.25
better = "lower"
```

Any value can differ by tier (`{ change = 3, nightly = 5 }`). Strings are templates:
`{name}` comes from the run (`work`, `token`, `rep`, `jobs`), the matrix, the step's
`vars`, `lab.toml` and `--set`. Other step fields: `warmup` (default 1), `tiers` (only
in these), `requires`, `before` and `after` (shell commands, once per step), `sdiag`
(record the scheduler's RPC counts before and after each run), `timeout` (seconds per
run). In `tools.toml`, `planned = "…"` marks a tool or feature that isn't built: its
rules show "waiting".

## Generated pipelines

```console
$ catena-bench gen dag --seed 2 --shape chain:50,fan:1x200,layers:10x20,wide:1000 \
    --job true --out /lab/e2
```

writes one folder per shape with `dag.json`, `job.sh`, `catena.yml`, `submit.sh` (the
bare `sbatch` loop with `--dependency=afterok`), `Snakefile`, `main.nf` and
`nextflow.config`. All four ask for the same resources (1 CPU, 64 MB, 5 minutes). The
shapes: `chain:N`; `fan:AxB` (A roots, each followed by B children); `layers:LxW` (each
job after one or two seeded jobs of the layer above; E1's 100-job DAG is `layers:10x10`);
`wide:N` (independent jobs). The same seed gives the same files on any machine.

Snakemake hands a job to Slurm only when its parents have finished, so on a DAG its
time to the last job accepted includes the jobs' run times and its status polling;
`--immediate-submit` would avoid that, but the Slurm plugin doesn't carry the
dependencies with it. Nextflow's submit-rate throttle is lifted in `nextflow.config`.
Both are noted in `tools.toml` beside their command lines, because they change the
comparison.

## Arrays (E5)

```console
$ catena-bench gen array --seed 5 --tasks 100,1000,10000 --kinds count,sweep \
    --fail 1% --sleep 1-30 --out /lab/e5
```

writes `count-N/` (`array: N`) and `sweep-N/` (a one-parameter sweep of N values) for
each size: `tasks.tsv` holds each task's seeded sleep and whether it fails on purpose,
`job.sh` runs one task, and `catena.yml`, `submit.sh` (one `sbatch --array`), `Snakefile`
(one job per task, as Snakemake does it) and `main.nf` (Nextflow's `array` directive)
run the same tasks. A step with `measure = "complete"` lets every task finish and
records `accepted_s` (until Slurm has every task, counted task by task with `squeue -r`
and `sacct`), `makespan_s` (first task started to last ended), `complete_s` and `failed`.
For catena it also runs `catena status` once at the end and counts `mismatches`, tasks
whose state in catena differs from sacct's. With `probe_every`, `catena show` (and the
API, when a `catena serve` is running) is timed that often while catena's run goes on
(`show_s`, `api_run_s`, `api_graph_s`); `catena-bench probe --run ID` does the same by
hand.

## Retries, reuse and snapshots (E4)

```console
$ catena-bench gen reuse --seed 4 --shape layers:10x10 --out /lab/e4
$ catena-bench gen repos --seed 4 --out /lab/e4/repos
```

`gen reuse` writes E1's DAG with data: every job writes one Lux output (`kind: blob`)
whose bytes follow from its name and its parents' outputs, which it reads as inputs, so
the harness knows what every output must hold. The same jobs come as a `Snakefile` that
writes `out/<job>.txt`. A step with `measure = "retry"` runs, in each repetition:

1. **first**: the whole pipeline, with one seeded job set to fail on its first attempt
   (a different one each repetition);
2. **retry**: `catena retry` (Snakemake: run again with `--rerun-incomplete`);
3. **only** and **downstream** (catena): one job, then that job and everything after
   it, with `--from-run` the retry.

Every job leaves a mark in `ran/` each time it starts, named with the phase, and the
harness hashes every output after each phase. It counts `unneeded_reruns` (jobs a phase
ran that it didn't need to), `missed_reruns`, `changed_outputs` (an output that existed
before a phase and changed or vanished in it) and `wrong_outputs` (missing or not what
it must be at the end). For catena it then plants a snapshot no run uses, makes both
look old and runs `catena gc`: `gc_removed_in_use` and `gc_kept_unused` must be zero.
The booklet asks for BLAKE3; SHA-256 from the standard library answers the same question
with nothing to install.

`gen repos` writes the four repository shapes, the same bytes on every machine for a
seed: `small` (12 files), `project-40m` (5,000 files, 40 MB), `stray-data` (the same with
a 30 MB file, over the 50 MB limit) and `ignored` (a `.gitignore` leaves the assets out),
each committed to git with a fixed author and date. A step with `measure = "snapshot"`
times catena's snapshot of each (inside a fresh Python, so start-up isn't counted)
against `git archive --format=tar.gz` of the same commit, checks that the same tree
gives the same hash every time (`hash_changes`) and that `stray-data` is refused with
the big file named (`unrefused`), and keeps each shape's hash in `hashes.json`. To
compare two machines:

```console
$ catena-bench run E4 --step snapshots --prepare      # on Linux, and on the Mac
$ catena-bench hashes results/E4/<linux run> results/E4/<mac run>
```

Sending a snapshot to a remote cluster (`remote-snapshot`) needs the nightly lab's
`lab-remote` profile and waits for it.

## The Lux hand-off (E3)

```console
$ catena-bench gen lux --seed 3 --rows 10000 --out /lab/e3     # langs: auto
$ catena-bench run E3 --prepare
```

`gen lux` writes the type matrix (`matrix.parquet`: integers of every width, floats with
NaN and infinities, booleans, strings in every script, large strings, dictionaries,
binary, dates, timestamps with and without a zone, decimals, lists, structs, nulls in
every column) and two pipelines that pass it from leg to leg: Python with pyarrow, then
polars, pandas, R and Julia where the machine has them (`--langs`), then a bash leg that
copies a blob and checks its SHA-256, then Python again. `roundtrip-sdk.yml` uses
Python's `lux` SDK; `roundtrip-plain.yml` uses each library on the `LUX_*` paths only.
It also writes `array-parts.yml` (an array whose tasks each write a part of one output)
and `contract-errors.yml` (a job that skips a declared output, one that writes an
undeclared one).

The `roundtrip` step compares every leg's table with the matrix, column by column (type,
nulls, values, with NaN equal to NaN) and writes `compare-<pipeline>-<token>.json`; a
difference that docs/lux.md names (`KNOWN` in handoff.py) is counted apart
(`known_diffs`) from one it doesn't (`unexpected_diffs`). The `seal-cost` step writes
one table (`mb` of it) four ways, each timed in a fresh Python after the table is
built: `lux` (the SDK), `plain` (the library's own writer into `$LUX_OUT_*`, then the
seal catena's driver runs), `direct` (the library's own writer, no Lux) and `same`
(pyarrow writing what the SDK writes, no Lux). `plain` against `direct` is the cost of
sealing; `lux` against `same` is the SDK's own cost, apart from its choice of zstd.

## The API and streams (E6)

```console
$ catena-bench seed-store --seed 6 --runs 10k,100k --events 30 \
    --stores 'sqlite:/lab/e6/store-{runs}.db,postgresql://catena:…@db/catena'
$ CATENA_BENCH_POSTGRES=postgresql://catena:…@db/catena catena-bench run E6 --step api
$ catena-bench run E6 --step streams          # where sbatch works
$ catena-bench slowest --store /lab/e6/store-100000.db
```

`seed-store` fills a run store with seeded history: finished runs of 3 to 9 jobs, about
30 events each, over the past year and 20 owners, written in batches through the store's
own connection (so the schema is whatever catena's migrations made). On Postgres each
size gets its own database next to the one named (`catena_bench_e6_<runs>`). A store
remembers what it was seeded with, so seeding again does nothing; an api step seeds
what it needs the same way.

A step with `measure = "api"` starts `catena serve` on the store and sends it requests
on a fixed schedule (an open loop, as k6's constant-arrival-rate does) in catena-app's
mix: the runs list, a run's detail, its timeline and its events. It records each
endpoint's median and p95 (`list_p95_ms`, `detail_p95_ms`, …), `errors`,
`achieved_rps` and the server's memory. A step with `measure = "streams"` starts a few
runs whose one job sleeps, opens N streams over them (`GET /runs/{id}/stream`), adds a
numbered `bench_tick` event to each run every few seconds as a job's driver would, and
then cancels the runs: every stream must have received every tick of its run
(`missed_events`), each within 5 seconds (`late_events`), and the runs list is timed
while the streams are open (`list_during_streams_p95_ms`). `slowest` prints the query
plans behind the runs list and a run's detail.

## A team server losing a replica (E7)

```console
$ export CATENA_BENCH_POSTGRES=postgresql://catena:…@db/catena
$ catena-bench run E7                 # baseline, chaos and resume, where sbatch works
$ catena-bench run E7 --step chaos --set stop=holder --set how=kill
```

A step with `measure = "ha"` starts replicas of `catena serve` (tools.toml's `replica`
command, with the run watcher on) on one Postgres run store, a database of the
harness's own on that server (`catena_bench_e7`), and a webhook receiver. Its `mode`:

- **baseline**: one replica, a few runs with a webhook, no failures. `hook_delay_s` is
  the time from a run's last job ending (sacct's End) to its webhook arriving.
- **chaos**: runs submitted to random replicas, and during each a replica is stopped
  (SIGTERM or SIGKILL, half each; `how` picks one) and started again `restart_after`
  seconds later. `stop` picks the replica: `random` (the booklet's), `holder` (the
  lease holder's, for more takeovers to time) or `other`. Every run must send exactly
  one webhook (`wrong_webhooks`); `takeover_s` is the time from stopping the lease
  holder to another replica holding the lease; every submission must be in the
  audit log (`audit_missing`).
- **resume**: streams follow one live run while replicas stop under them. A client
  whose replica goes reconnects to the next with `Last-Event-ID`, as EventSource does
  through a load balancer, and must end with every event of the run once
  (`missing_events`, `repeated_events`).

The change tier runs the watcher every 5 s; the nightly tier keeps catena serve's
default of 60 s. The lab's Keycloak and load balancer aren't part of the change tier:
`--no-plugins` and one token stand in for sign-in, and the client moves between
replicas itself.

## Insights and tuning (E10)

```console
$ catena-bench gen history --seed 10 --pipelines 30 --runs 50 --out /lab/e10
$ catena-bench seff-report /lab/e10 --pipelines 10 > seff.txt     # for a hand-written key
$ catena-bench load-history /lab/e10 --store /lab/e10/e10.db
$ CATENA_STORE=/lab/e10/e10.db catena insights e10-p00
$ catena-bench run E10 --prepare
$ catena-bench check E10 <run> --answer-key my-key.csv           # optional
```

`gen history` gives each pipeline 2 to 4 jobs, each with a true distribution of peak
memory, elapsed time and CPUs kept busy, and what its manifest asks for: about 40% of
jobs over-ask, 15% under-ask memory (some of their runs end out of memory) and the rest
ask for about the right amount. It writes `history.jsonl` (the runs, as accounting
reports them), `truth.json` and `answer-key.csv`: what a careful person would set,
from the true distribution (p95 peak plus 20% rounded up to 256 MB, p95 elapsed plus
30% in whole minutes, enough CPUs to keep them 90% busy). `check --answer-key` scores
the saved recommendations against another key instead, such as one written by hand
from `seff-report` as the booklet asks.

Each rep of a step is one pipeline:

- `recommend` loads the pipeline's history into a fresh run store and asks catena's
  Insights. A value more than 10% (and one step) from the key is a miss; a value
  Insights kept as the manifest has it is a miss only past 20%, since Insights doesn't
  recommend changes under 10%. Each pipeline's scored values go to `recommend/`.
- `replay` runs the pipeline 50 times in each `optimize:` mode (the tools `off`,
  `suggest` and `auto`) against a fresh store holding its first 10 runs. catena's
  Tuner sets each job's requests as it does at submit, the job's use is drawn from its
  true distribution (inputs growing where `truth.json` says), a run over its memory or
  time ends out of memory or by timeout, and catena's hook for those (`after_final`)
  sees it as it would from Slurm. It needs no cluster: one only adds hours and noise.
  `over_mem_ratio` is the memory over-askers asked for against what their manifests
  ask, in the same runs.
- `jump` replays in `auto` with the first job's input doubling after 20 runs, and
  checks that a failure after a change is followed by tuning paused for the job and a
  next run that completes.

## Watching (E2)

A step with `measure = "watch"` runs each tool's `watch` command, which submits a long
pipeline (jobs that `sleep 60`) and keeps watching it. Once every job is in, the harness
reads the scheduler's counters, sleeps for `minutes`, and reads them again: the result is
`rpc_per_min`, every request slurmctld served in that window except `sdiag`'s own, and a
note naming the busiest request types. `no-watcher` submits with the sbatch loop and
asks nothing, which gives the controller's floor. Nothing else should use the controller
during a watch step.

`catena-bench load --pending N` holds N jobs named `cbload_*` in the queue as background
load (they never run), and `--remove` cancels them. Every count leaves them out. E2's
`submit-busy` step adds and removes them itself.

## Faults (E1)

A step with `measure = "fault"` starts each tool's `start` command on a fresh copy of the
DAG, breaks something at a random moment between `fault_after` and `fault_within` seconds,
lets the tool recover as its user would, and counts in sacct what Slurm really did:

| Fault | What happens |
| --- | --- |
| `kill-client` | `kill -9` of the tool and everything it started |
| `lost-answer` | one submit (chosen from the seed) reaches slurmrestd and is accepted, then the connection is reset before the answer gets back |
| `restd-down` | slurmrestd can't be reached for `down_s` seconds |
| `ctld-restart` | the lab's `ctld_restart` command, which needs root on the controller; without it the fault is skipped and says why |

`lost-answer` and `restd-down` need a tool that talks to slurmrestd. The harness puts its
own small proxy between catena and slurmrestd (the role toxiproxy has in the booklet),
through a copy of the cluster profile in the run's folder; your own profile isn't
changed. The sbatch loop and Snakemake talk to slurmctld directly, so those two faults
are recorded as not applying to them.

Recovering: once the jobs Slurm has are finished (never over running jobs), the tool's
`recover` command runs once if anything is missing: `catena retry`, or Snakemake run
again. The sbatch loop has none, which is the baseline's point. Metrics: `duplicates`
(jobs Slurm ran twice), `submitted_twice`, `missing` (never completed, even after
recovery), `recovered`, `needed_retry`, and for catena `orphans` (jobs Slurm has that
catena's run store doesn't know) and `recorded`.

Only one `catena-bench run` per user goes at a time, since every count is "this user's
jobs since the run began": a second one is refused.

## Result format

```text
results/E2/2027-02-03_8c1d2e4_nightly/
  manifest.json      the cluster, its settings, each tool's version, the machine, the seed
  samples.jsonl      one line per measurement (and per skip or failed run)
  samples.parquet    the same measurements as a table (catena-bench collect)
  sdiag.jsonl        the scheduler's counters, every minute
  summary.md         every rule's verdict, medians and p95, skips, failed runs
  summary.json       the same for the results paper and CI
  notes.md           what was observed that isn't a number (yours to write)
  logs/<step>/       each run's output
```

A sample line:

```json
{"exp": "E2", "tier": "change", "step": "submit", "tool": "catena",
 "setting": {"shape": "chain:10"}, "rep": 0, "warmup": false,
 "metric": "accepted_s", "value": 0.79, "unit": "s", "token": "cb1f2e3d4c",
 "t": "2026-12-30T05:40:11.204118Z"}
```

Metrics of a submit step: `accepted_s` (to the last job accepted), `per_job_ms`,
`jobs_seen`, `duplicates` (job names seen twice), `missing`, `cpu_s` (the tool's own CPU),
`rpc_total` and `rpc_user` (scheduler requests during the run, with `sdiag = true`),
`exit_code`.

Results go to `bench/results/` (ignored by git), or `$CATENA_BENCH_RESULTS`.

## Verdicts and statistics

The rules of booklet section 2: medians and p95, never the best run; catena judged by the
ratio of its median to the baseline's, with a 95% bootstrap interval (10,000 resamples,
fixed seed); a pass needs the whole interval to clear the bar. Verdicts:

- **pass** and **fail**: the whole interval is on one side of the bar.
- **inconclusive**: the interval straddles it; more repetitions are needed.
- **waiting**: the catena feature isn't built yet.
- **no-data**: the step doesn't run in this tier, or a tool was missing (the reason is
  given).

A rule with several settings takes the weakest one's verdict. `check` exits 1 when a
rule fails, so a CI job can gate on it; the change tier in CI only reports, because a
shared runner is too noisy for an absolute bar.

## Testing the harness

```console
$ pip install -e "bench[test,parquet]"
$ pytest bench/tests
```

The tests need no Slurm: a fake tool "submits" by appending to a ledger the fake Slurm
reads. With catena and Snakemake installed they also check that the generated
`catena.yml` and `Snakefile` are ones those tools accept.

## What it never does

- **Spend money.** No command creates cloud resources. `catena-bench cloud` (the
  booklet's CycleCloud and AKS runs) is not written: the paid 0.9 runs, about CA$3, wait
  for the maintainer's agreement, and the cost guards come with them.
- **Cancel jobs it didn't see its tools submit.** After each run it cancels that run's
  jobs and nothing else. If the user it runs as still has jobs queued two minutes before a
  run, the run is refused rather than measured on a busy queue: use a user with nothing
  else queued, as the plan's "empty queue" rule asks.
- **Ask catena what happened.** catena is what's being tested, so every count comes from
  Slurm's own commands.
