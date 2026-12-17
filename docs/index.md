---
title: catena
hide:
  - navigation
  - toc
---

<div class="catena-hero" markdown>

# catena

<img class="catena-hero__logo" src="img/catena-logo.svg#only-light" alt="catena logo">
<img class="catena-hero__logo" src="img/catena-logo-dark.svg#only-dark" alt="catena logo">

<p class="catena-hero__tagline">Language-agnostic DAGs of Slurm jobs, defined in YAML, with data handed between tasks in any language.</p>

[Get started](#quickstart){ .md-button .md-button--primary }
[Pipelines](pipelines.md){ .md-button }
[Lux](lux.md){ .md-button }
[GitHub :fontawesome-brands-github:](https://github.com/c-demone/catena-py){ .md-button }

</div>

<div class="grid cards" markdown>

-   :material-language-python: __Any language__

    ---

    Python, R, Julia, MATLAB, bash, Stata or compiled binaries. catena works out the interpreter and environment modules for each script.

-   :material-graph-outline: __Pipelines on Slurm__

    ---

    Dependencies become native Slurm `--dependency` clauses. Cycles and bad references are caught before anything is submitted.

    [:octicons-arrow-right-24: Pipelines](pipelines.md)

-   :material-database-arrow-right-outline: __Data between tasks__

    ---

    Lux passes tables (Parquet/Arrow) and files between jobs. Use the SDK, or just read and write files.

    [:octicons-arrow-right-24: Lux](lux.md)

-   :material-console: __A CLI that shows you what's happening__

    ---

    `catena plan`, `run --wait`, `status --watch` and `runs`, all rendered with rich.

    [:octicons-arrow-right-24: Command line](cli.md)

</div>

![Each task runs in its own language; outputs go to the tasks that read them](images/diagrams/pipeline-light.svg#only-light)
![Each task runs in its own language; outputs go to the tasks that read them](images/diagrams/pipeline-dark.svg#only-dark)

📝 **Note**: catena talks to `slurmrestd` and generates JWTs with `scontrol token`, so it runs on a machine that is part of the cluster (a login or head node). `catena plan` works anywhere.

## Quickstart

No cluster at hand? [Try it on your laptop](try-it.md) with the Docker Slurm cluster that comes with catena. How the CLI, the server, the apps and the enterprise edition relate: [How it fits together](architecture.md).

📍 Install catena (Python ≥ 3.10). The `lux` extra adds pyarrow and polars for the Lux SDK.

<div class="termy">

```console
$ pip install "catena[all] @ git+https://github.com/c-demone/catena-py@v0.7.0"
---> 100%
```
</div>

Extras: `lux` (data hand-off), `serve` (the HTTP API), `monitor` (the terminal monitor), `all` (everything).

📍 Describe your cluster in `~/.catena/conf.yml` ([clusters and credentials](clusters.md), [schema](models/config.md)):

```yaml
version: 1.0
clusters:
  my_slurm_cluster1:
    backend: slurm
    api_host: localhost
    api_port: '6820'
    api_version: '0.0.40'   # the slurmrestd API version your cluster serves
```

📍 Validate and run the example pipeline:

<div class="termy">

```console
$ cd examples/3_lux_pipeline
$ catena plan pipeline.yml
$ catena run pipeline.yml --wait
```
</div>

See [Example 4](examples/example4.md) for a walk-through.

## Roadmap

- [x] Jobs in any language, submitted through the Slurm REST API
- [x] Job manifests with reusable options and `!include`
- [x] Pipelines (DAGs) with native Slurm dependencies
- [x] Data between jobs with Lux
- [x] Rich command line
- [ ] Visual DAG editor (shares its canvas with the Rubix desktop app)
- [ ] Rust implementation of Lux (`lux` CLI, `lux-core`, PyO3 bindings)
- [ ] Remote submission from outside the cluster
