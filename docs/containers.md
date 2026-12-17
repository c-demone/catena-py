# Containers (Apptainer)
---

A job can run its script inside a container image, so it gets the same Python, R or
CUDA libraries on every node and on every cluster. HPC clusters run containers with
**Apptainer** (formerly Singularity), which needs no root and no daemon: catena's job
driver calls `apptainer exec`.

```yaml
jobs:
  - train:
      job_script: train.py
      container: docker://pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime
      outputs: {model: {kind: blob}}
```

The longer form:

```yaml
      container:
        image: /shared/images/torch-2.5.sif   # a .sif file, or docker://, oras://, library://
        gpu: true                             # pass the node's NVIDIA GPUs through (--nv)
        bind: [/scratch, '/data:/data:ro']    # more folders to bind
        options: ['--cleanenv']               # more apptainer exec options
```

## What runs where

Only your script runs in the container. The job driver runs on the node and does
everything around it:

- It loads `env_modules` first. If your cluster provides Apptainer as a module,
  list it: `env_modules: [apptainer]`.
- It binds what the script needs: the script's temporary folder and the
  [Lux](lux.md) root. Apptainer already binds your home folder, the working
  directory and `/tmp`, so `LUX_IN_*` and `LUX_OUT_*` paths work inside the
  container unchanged.
- It applies `retries` and `timeout` to each run of the container, and seals the
  outputs afterwards.

The environment passes through, as Apptainer does by default: `LUX_*`, `CATENA_*`
and your `env_extra` are all visible inside. `options: ['--cleanenv']` turns that
off, but then your script must find its outputs some other way.

The image must have whatever the script's first line asks for: `#!/usr/bin/env
python3` needs `python3` in the image. To read and write Lux tables with the `lux`
SDK, the image needs `pyarrow`, the same as on the node.

## Images

- **A `.sif` file on the shared filesystem** is fastest: nothing to download.
  Build it once with `apptainer build torch.sif docker://pytorch/pytorch:…`.
- **`docker://…`** works without preparation. Apptainer pulls the image and converts
  it on the node the first time, then caches it in `~/.apptainer/cache`. On a busy
  cluster, prefer a `.sif`.

## When it fails

If neither `apptainer` nor `singularity` is on the node's `PATH`, the job fails with
exit code 5 and this message:

```text
catena: 'train' runs in a container, but apptainer (or singularity) is not on PATH on node12; load it with env_modules
```

Its events show `container_missing`. A job that started its container has a
`container` event naming the image.
