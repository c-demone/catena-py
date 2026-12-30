# Run on your machine (local executor)
---

Every catena install has a cluster profile named `local`: run a pipeline, or part of
one, on the machine you're on instead of submitting it to Slurm.

```console
$ catena run pipeline.yml --cluster local --wait
```

It's useful for working on a job before it goes to the cluster, for small
pipelines, and for trying catena with no cluster at all. `cluster_profile: local`
in a manifest works too, and needs no catena config.

![With --cluster local, the same job driver runs on your machine](images/diagrams/local-light.svg#only-light)
![With --cluster local, the same job driver runs on your machine](images/diagrams/local-dark.svg#only-dark)

## What's the same

A local run is a run like any other. Each job gets the same job driver a cluster job
gets, so the following all work, and the run is recorded in the run store:

- Lux inputs and outputs, sealed the same way
- `retries`, `timeout`, [job arrays](arrays.md) (with `array_parallel` as the limit,
  otherwise one task per CPU) and [containers](containers.md), when Apptainer is
  installed
- dependencies: `afterok`, `afterany`, `afternotok` and `after`, with a job skipped
  when its parent fails
- the events, CPU time and peak memory for `catena show`, `catena monitor` and
  `catena serve`
- `catena status`, `catena logs`, `catena cancel` and
  [`catena retry`](operations.md#retry-from-the-failed-step)

`catena run` returns as soon as the jobs have started, as on a cluster. Each job has a
small supervisor process that carries on in the background, waits for the job's
parents, runs it and records how it went. `--wait` follows the run as usual.

## What's different

- **Slurm options are ignored**: partitions, CPUs, memory and `time_limit`. Use
  `timeout` to limit a job's run time.
- **Environment modules are loaded only if this machine has a module system**; if
  not, they're skipped with a note in the job's stderr.
- **The environment is yours**: a local job gets your shell's environment (without
  cluster tokens) plus `env_extra`, so the `python3` on your `PATH` runs the
  script.
- **Scripts on the cluster** (`job_script: cluster:…`) can't run here.
- **Linux and macOS only.** On Windows, run catena in WSL.
- Job ids look like `local-3f9a1c2b`. The supervisor's files are in
  `~/.catena/local/<job id>/`.

## Working on one job

Combined with [partial runs](operations.md#run-part-of-a-manifest), you can work on
one job locally against the outputs of an earlier run:

```console
$ catena run pipeline.yml --cluster local                   # the whole pipeline, once
$ catena run pipeline.yml --cluster local --only stats --from-run latest
```

The earlier run's outputs must be readable from this machine. That's the case for
a local run, or for a cluster run whose Lux root is mounted here.

### Against a sample of a remote run's outputs

Outputs of a remote cluster run stay on the cluster. `--sample` copies a sample of
each one the local jobs read, over ssh (the profile's `ssh_files`, as for
[previews](serve.md)), and the local run reads that:

```console
$ catena run pipeline.yml --cluster local --only stats --from-run 20261230-1201-ab12cd --sample
stats … clean.rates: a sample of 3 of 120 files (61.9 MB, 1500000 of 60000000 rows) from run 20261230-1201-ab12cd
```

- A table's sample is its first files, in its manifest's order, up to 64 MB per
  output (`--sample 256` for more; `$CATENA_SAMPLE_MAX_MB` sets the default). A blob
  is copied whole or not at all.
- The sample is kept under `<lux root>/_samples/<run>/<job>/<output>/`, sealed, with a
  `sample` entry in its `_lux.json` saying how many files and rows it holds of how
  many; a later run that samples the same output uses that copy.
- The run's events have a `sampled` entry for each output, so the run says it ran
  on a sample.

A job sees a sample as it sees any Lux input, with fewer rows: code that expects
every row (a count, a total) gives a smaller answer here than on the cluster.
`POST /runs` takes the same as `"sample_mb"`.

## A local profile of your own

To give it another name or keep it next to your clusters, add a profile with
`backend: local`:

```yaml
clusters:
  laptop:
    backend: local
```
