# catena test cluster

A one-container Slurm cluster for trying catena end to end: `slurmctld`, `slurmd`
and `slurmrestd` (Slurm 23.11, REST API v0.0.40) on Ubuntu 24.04, with catena
installed from this repository.

It is sized for a laptop (Mac or Windows) or a small server: the container is
capped at **2 CPUs and 2 GB of RAM**, and Slurm hands out 2 CPUs and 1.5 GB to jobs.
It uses about 60 MB when idle and under 200 MB running the example.

## Requirements

- Docker Desktop (macOS, Windows with WSL 2) or Docker Engine + the compose plugin (Linux)
- About 300 MB of disk for the image
- Intel or Apple Silicon: the image builds natively on both

## Start it

```bash
cd dev/slurm
docker compose up -d --build     # first start builds the image (~2 minutes)
docker compose logs -f           # wait for "ready: jobs run as 'catena'", then Ctrl-C
```

## Run the example pipeline

```bash
docker compose exec -u catena slurm bash -l /data/dev/slurm/run-example.sh
```

This checks the connection (`catena check`), prints the DAG (`catena plan`) and runs
`example/pipeline.yml` (Python → Python → bash, data through Lux) with `--wait`.

Or work in a shell:

```bash
docker compose exec -u catena slurm bash -l
cd /data/dev/slurm/example
catena check --cluster dev
catena run pipeline.yml --wait --poll 2
catena runs
sinfo; squeue
```

Your repository is mounted at `/data`, so edits on the host are picked up at once
(catena is installed in editable mode). Runs, Lux data and logs live in
`/home/catena/lux/<run-id>/`; Slurm job logs go to `<run-id>/_catena/logs/`.

## Newer Slurm

For Slurm 25.11 (REST API v0.0.41–v0.0.44) on Ubuntu 26.04:

```bash
SLURM_BASE=ubuntu:26.04 SLURM_TAG=25.11 docker compose up -d --build
```

Use the same two variables with the other `docker compose` commands, or put them in
a `.env` file here.

## Use it from your own machine

slurmrestd is on `127.0.0.1:6820` and `/home/catena/catena` is ready as a work
folder, so catena on your machine can treat this as a remote cluster: see
*Guide → Remote execution* in the docs.

## Change the size

Edit `compose.yml`:

| setting | default | meaning |
| --- | --- | --- |
| `cpus` | `2.0` | CPUs the container may use |
| `mem_limit` | `2g` | memory the container may use |
| `SLURM_CPUS` | `2` | CPUs Slurm offers to jobs (keep ≤ `cpus`) |
| `SLURM_MEMORY_MB` | `1536` | memory Slurm offers to jobs (keep ~500 MB below `mem_limit`) |
| `CATENA_SETUP` | `1` | install catena from `/data` on start; `0` for a bare Slurm box |
| `SLURM_ACCOUNTING` | `1` | run slurmdbd + MariaDB (job history, CPU time); `0` saves about 150 MB |

Then `docker compose up -d` again.

## Stop it

```bash
docker compose stop      # keep everything, start again with `docker compose start`
docker compose down      # remove the container; runs and the catena install are kept
docker compose down -v   # remove everything, including the volumes
```

## Notes

- The container runs **privileged** so `slurmd` can manage processes. It is a local
  test box: don't run it on a shared or public host.
- slurmrestd listens on `127.0.0.1:6820` on the host, ready for testing catena
  from outside the cluster (v0.3.0).
- On Windows, clone with Git's default settings; `.gitattributes` keeps the shell
  scripts with LF line endings.

See *Development → Test cluster* in the docs for how it works and how to debug it.
