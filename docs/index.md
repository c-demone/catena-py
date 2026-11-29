<p align="center">
  <img src='img/catena-logo.svg' width=420px/>
</p>

---
**<code>catena</code> – language-agnostic DAGs of Slurm jobs**
---
<code>catena</code> submits scripts written in any language to a Slurm cluster through the Slurm REST API (`slurmrestd`). Jobs are described in YAML *job manifests*; dependencies between them become native Slurm dependencies, and data moves between tasks through [Lux](lux.md), an on-disk format any language can read.

📝 **Note**: catena talks to `slurmrestd` and generates JWTs with `scontrol token`, so it runs on a machine that is part of the cluster (a login or head node). `catena plan` works anywhere.

---
📋 **Key Features**
---

- [x] Job classes for orchestrating work through Slurm programmatically in Python
- [x] Schemas with sensible defaults and validators for the Slurm `job/submit` request
- [x] *Job manifests* for organising many jobs in different languages, with `!include` for large projects
- [x] *Pipelines*: DAGs of interdependent jobs using native Slurm dependencies ([docs](pipelines.md))
- [x] Passing data between jobs in any language with Lux ([docs](lux.md))
- [x] A rich command line: `plan`, `run --wait`, `status --watch`, `runs` ([docs](cli.md))
- [ ] Visual DAG editor (shares its canvas with the Rubix desktop app)
- [ ] Rust implementation of Lux (`lux` CLI, `lux-core`, PyO3 bindings)
- [ ] Remote submission from outside the cluster

---
**Quickstart**
---

📍 Install catena (Python ≥ 3.9). The `lux` extra adds pyarrow and polars for the Lux SDK.

<div class="termy">

```console
$ pip install "catena[lux] @ git+https://github.com/c-demone/catena-py@v1.0.0"
---> 100%
```
</div>

📍 Describe your cluster in `~/.catena/conf.yml` ([schema](models/config.md)):

```yaml
version: 1.0
clusters:
  my_slurm_cluster1:
    backend: slurm
    api_host: localhost
    api_port: '6820'
    api_version: '0.0.40'   # the slurmrestd API version your cluster serves
```

📍 Validate and run an example pipeline:

<div class="termy">

```console
$ cd examples/3_lux_pipeline
$ catena plan pipeline.yml
$ catena run pipeline.yml --wait
```
</div>

See [Example 4](examples/example4.md) for a walk-through.
