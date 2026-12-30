# Insights
---

Every run records what each job asked for and, from Slurm accounting, what it used.
Insights read that back per job of a pipeline, over its recent runs: CPUs, memory and
time asked for against used, how long it waited in the queue, core-hours and how it
ended. From that, catena recommends what to ask for next time, and can apply it.

```console
$ catena insights                      # pipelines with runs
$ catena insights nightly              # one pipeline: the table and recommendations
nightly  optimize: suggest  last 20 runs · nightly

 job     runs  memory MB (asked / peak)  time (limit / longest)  CPUs (eff.)  wait p50  core-h  ended
 ──────────────────────────────────────────────────────────────────────────────────────────────────
 clean     20  16384 / 2040              240 min / 10m00s        8 (19%)      30s       26.7    20 completed
 train     20  65536 / 61204             720 min / 6h12m         16 (94%)     4m10s     1984.0  19 completed, 1 out_of_memory

recommendations
  → clean memory: 16384 → 2560 MB  peak memory over 20 runs: p95 2038 MB, highest 2040 MB; plus 20%
  → clean time: 240 → 13 min  elapsed over 20 runs: p95 10 min, longest 10 min; plus 30%
  → clean cpus: 8 → 2 CPUs  CPU efficiency 19% (median of 20 runs): the busiest used 1.5 CPUs of 8
  · train cpus: CPU efficiency 94%: all 16 CPUs stay busy, so more might make it faster, if the code uses them
```

`--json` gives the whole report; `--job` one job; `--window N` how many recent runs.

## What a job is, across runs

A pipeline is what its runs have in common: the manifest's `name:` when it sets one,
otherwise the manifest file's path. (A manifest sent to `catena serve` as text uses its
project folder.) Give a pipeline a `name:` when its manifest moves or is sent as text.

A job is its pipeline and its name. Its history goes back through the recent runs and
stops at the first run where the job ran different code (its script, command,
arguments, container, modules or environment), or read an input more than twice as
big or small as in the newest run. Measurements of a job that has changed say little
about its next run. The report says how many runs were left out and why.

Input sizes come from the Lux manifests of the outputs a job reads, so they're known
when this machine can read the run's Lux root; for a remote run, only code changes
start a new history.

## What it recommends

| | rule (defaults) | applied by `auto` |
| --- | --- | --- |
| memory | the 95th percentile of peak memory plus 20%, rounded up to 256 MB, never below the highest peak; a run that ran out of memory counts with at least its request. After an out-of-memory end, at least the request times 1.25 | yes |
| time limit | the 95th percentile of elapsed time plus 30%, never below the longest run; after a timeout, the limit times 2 | yes |
| CPUs | fewer when CPU efficiency (CPU time ÷ elapsed × CPUs) stays under 50%: enough that the busiest run would have kept them 90% busy. Over 90% is flagged | yes (fewer only) |
| partition | another partition this pipeline uses whose recent queue wait was under half this one's | no: check the job fits there |
| array parallelism | `array_parallel` sized so the array takes about an hour | no |
| reuse | a job that ran the same code on the same Lux inputs as an earlier completed run, so `--from-run` could have reused its outputs | no (until after 1.0) |

Memory, time and CPU recommendations need three completed runs, and changes under 10%
aren't recommended. Every number is a setting:

```yaml
optimize:
  mode: suggest          # off | suggest (the default) | auto
  window: 20             # recent runs to look at
  min_runs: 3
  percentile: 95
  memory_headroom: 0.2
  time_headroom: 0.3
  cpu_low: 0.5
  cpu_high: 0.9
  oom_factor: 1.25
  timeout_factor: 2.0
  min_change: 0.1
  size_factor: 2.0
  memory_step_mb: 256
  array_target_minutes: 60
```

`optimize: auto` is short for `optimize: {mode: auto}`.

## Applying recommendations

The manifest stays the source of truth. A value catena applies is recorded on the run
(what the job asked for, and a `tuned` event saying what changed, from what and why)
and kept in the run store, never written into the manifest.

**By hand** (in any mode but `off`):

```console
$ catena insights nightly --apply clean               # memory, time and CPUs
$ catena insights nightly --apply clean --only memory
$ catena insights nightly --reset clean               # back to the manifest's values
```

An applied value is used at every submit until it is reset.

**Automatically**, with `optimize: auto`: at submit, catena applies each job's memory,
time and CPU recommendations, within these guardrails:

- Never below the highest peak memory, or the longest run, in the job's history.
- Within the limits the cluster profile sets (an admin's, on a team server):

  ```yaml
  clusters:
    hpc:
      optimize_limits:
        memory_mb: {min: 512, max: 192000}
        time_minutes: {max: 2880}
        cpus: {min: 1, max: 64}
  ```

  A limit that would take a value below that floor leaves the job as the manifest has
  it.
- A job that ends out of memory, or by timeout, after catena changed that request
  pauses tuning for the job: the next run, and `catena retry`, ask for the manifest's
  own value again. A `tuned` event says so. `catena insights nightly --resume clean`
  turns it back on once someone has looked.

```console
$ catena events latest --json | jq 'select(.kind == "tuned")'
```

## Over the API

| | |
| --- | --- |
| `GET /api/v1/pipelines` | pipelines with runs: `pipeline` (the key), `name`, `runs`, `last_submitted` |
| `GET /api/v1/pipelines/{pipeline}/insights` | the report (`?job=`, `?window=`); `{pipeline}` is the key or a unique short name, and may contain slashes |
| `POST /api/v1/pipelines/{pipeline}/jobs/{job}/apply` | apply recommendations (`{"kinds": ["memory"]}`, or all) |
| `POST /api/v1/pipelines/{pipeline}/jobs/{job}/reset` | back to the manifest's values |
| `POST /api/v1/pipelines/{pipeline}/jobs/{job}/resume` | turn tuning back on after a pause |

On a team server each user sees insights over their own runs (admins over everyone's),
and the three changes are in the [audit log](audit.md) as `insights.apply`,
`insights.reset` and `insights.resume`. The TypeScript client has `pipelines()`,
`insights()`, `applyRecommendations()`, `resetTuning()` and `resumeTuning()`, and
[`catena mcp`](mcp.md) has `list_pipelines` and `pipeline_insights` for assistants.
