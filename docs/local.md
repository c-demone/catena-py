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
a local run, or for a cluster run whose Lux root is mounted here. Outputs of a
remote cluster run stay on the cluster, and catena says so. Since v0.8 you can
preview the first rows of a remote table output over ssh (`GET
/runs/{id}/outputs/{job}/{output}/preview`); using such a sample as a local run's input
comes with v0.9.

## A local profile of your own

To give it another name or keep it next to your clusters, add a profile with
`backend: local`:

```yaml
clusters:
  laptop:
    backend: local
```
