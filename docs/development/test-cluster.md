# Test cluster
---

`dev/slurm/` is a one-container Slurm cluster for running catena against a real
`slurmrestd`: on a Mac, a Windows laptop or a small Linux server. The unit tests
(see [Testing](testing.md)) never need it; use it to check request bodies, job
scripts and Lux data on a real scheduler before a release.

| | |
| --- | --- |
| Slurm | 23.11 from Ubuntu 24.04 (default), or 25.11 from Ubuntu 26.04 (`slurmctld`, `slurmd`, `slurmrestd`, munge) |
| REST API | v0.0.40 (23.11) or v0.0.41–v0.0.44 (25.11), JWT auth; catena's profile uses the newest one served |
| Size | container capped at 2 CPUs / 2 GB; Slurm offers 2 CPUs / 1.5 GB to jobs; ~60 MB idle, ~185 MB running the example; image ≈260 MB |
| catena | installed from the repo (editable) into `/opt/catena`, profile `dev` |
| Accounting | slurmdbd with MariaDB (`SLURM_ACCOUNTING=1`, the default), so `sacct` and the REST accounting endpoints work; `0` leaves the database out (about 150 MB less) |
| Ports | slurmrestd on `127.0.0.1:6820`; ssh on `127.0.0.1:2222` (keys only: put public keys in `dev/slurm/ssh/*.pub`) |
| Users | `catena` (jobs from inside, and the remote profile); `alice` and `bob` for a team server to run jobs as (`TEAM_USERS`) |

## Quick start

```console
$ cd dev/slurm
$ docker compose up -d --build
$ docker compose logs -f          # wait for "ready: jobs run as 'catena'"
$ docker compose exec -u catena slurm bash -l /data/dev/slurm/run-example.sh
```

`run-example.sh` runs `catena check --cluster dev`, `catena plan` and
`catena run --wait` on `dev/slurm/example/pipeline.yml`, then prints the report the
last job wrote:

```text
  job      slurm id   after                    state
 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  clean           1   —                        COMPLETED
  stats           2   clean (afterok)          COMPLETED
  report          3   clean, stats (afterok)   COMPLETED
                                                          ✔ all 3 jobs completed
```

**Slurm 25.11** instead of 23.11 (Ubuntu 26.04, Python 3.14):

```console
$ SLURM_BASE=ubuntu:26.04 SLURM_TAG=25.11 docker compose up -d --build
```

Use the same two variables with every `docker compose` command for that cluster
(or put them in a `.env` file next to `compose.yml`). Both versions share the
volumes; the catena install is rebuilt when the Python version changes.

To work interactively: `docker compose exec -u catena slurm bash -l`. The repository
is at `/data`; edits on the host are live.

To use it as a **remote** cluster from your own machine (the way catena runs from a
laptop), point a profile at `127.0.0.1:6820` with `work_dir: /home/catena/catena`:
see [Remote execution](../remote.md#try-it-with-the-test-cluster).

## How it's put together

![The test cluster is one container: a full Slurm with slurmrestd](../images/diagrams/test-cluster-light.svg#only-light)
![The test cluster is one container: a full Slurm with slurmrestd](../images/diagrams/test-cluster-dark.svg#only-dark)

| File | Role |
| --- | --- |
| `Dockerfile` | Ubuntu 24.04 + Slurm packages + Python; no build steps beyond `apt` |
| `compose.yml` | resource caps, the `/data` mount, volumes for `/home/catena` and `/opt/catena` |
| `slurm.conf.template` | one node, one `debug` partition; `@HOST@`, `@CPUS@`, `@MEMORY_MB@` filled in at start |
| `cgroup.conf` | cgroup plugin auto-detected, no constraints (Docker already caps the container) |
| `entrypoint.sh` | creates users and keys, renders `slurm.conf`, starts munge → slurmctld → slurmd → slurmrestd, waits for the node to be idle |
| `setup-catena.sh` | venv in `/opt/catena`, `pip install -e /data[lux]`, writes `~catena/.catena/conf.yml` |
| `run-example.sh` | the smoke test above |
| `example/` | three-job pipeline: Python (pyarrow) → Python (polars) → bash |

Choices worth knowing:

- **One container, one node.** Enough to exercise submission, dependencies,
  states, job scripts and Lux; a second node would double the memory for no new
  coverage. Multi-node behaviour (job arrays across nodes) is for a later release.
- **Accounting on by default.** slurmdbd and a small MariaDB give catena's job
  monitor real CPU time and job history. Peak memory stays empty in the container:
  Slurm's memory sampling doesn't see the job's processes there (`sacct` shows no
  MaxRSS either); on a real cluster it does. With `SLURM_ACCOUNTING=0` slurmrestd
  runs with only `openapi/slurmctld`.
- **Privileged.** `slurmd` manages processes and cgroups; `privileged: true` is the
  reliable way on Docker Desktop and Linux alike. It's a local test box only.
- **cgroup v1 and v2.** Docker Desktop and recent Linux use cgroup v2, where
  slurmd needs a `system.slice` cgroup and the controllers handed down from the
  container's root cgroup. `entrypoint.sh` sets that up (the same steps
  docker-in-docker uses) before starting slurmd. CI runs on cgroup v2.
- **Ubuntu packages, not a source build.** The image builds in about two minutes
  on Intel and Apple Silicon. Two Slurm versions are available through the Ubuntu
  release the image is built from; CI tests both.

## What it found

Running the example against slurmrestd v0.0.40 found request fields that the
fake cluster in the unit tests accepted but Slurm rejects. v0.2.0 fixes them in
`catena/lib/slurm_payload.py`:

| Field | catena sent | slurmrestd v0.0.40 wants |
| --- | --- | --- |
| `script` | only inside `job` | at the top level (catena now sends both) |
| `current_directory` | old name | `current_working_directory` (defaults to the manifest's folder) |
| `standard_out`, `standard_in` | old names | `standard_output`, `standard_input` |
| `memory_per_node`, `time_limit`, … | plain numbers or `"2G"` | `{"set": true, "infinite": false, "number": N}` in MB / minutes |
| `mail_type`, `exclusive`, … flags | strings | lists of upper-case flags; `NONE` is rejected (left out) |
| model defaults | every sbatch option, unset ones included | only the options the manifest sets |
| stdout / stderr | `slurm-%j.out` in the working directory | `<lux_root>/<run>/_catena/logs/<job>-%j.out` / `.err` (an unwritable working directory made jobs fail) |

Manifests can now use friendly units: `memory_per_node: 2G` or `512M`,
`time_limit: "01:30:00"` or `"1-00:00"`.

Two smaller fixes came out of it: jobs with only a `command:` (no `job_script`) build
a bash script, and `--log-level` works after the subcommand
(`catena run x.yml --log-level DEBUG`).

## `catena check`

```console
$ catena check --cluster dev
✔ controller slurm: UP
✔ API v0.0.40 is served (available: 0.0.40)
```

It asks slurmrestd which API versions it serves (`/openapi/v3`) and pings the
controller with the profile's token. If the profile's `api_version` isn't served it
says which ones are, which is the usual cause of `HTTP 404 without JSON` errors.

## Debugging

```console
$ docker compose exec slurm bash          # as root
# tail -f /var/log/slurm/*.log            # slurmctld, slurmd, slurmrestd
# sinfo; squeue; scontrol show job <id>
# scontrol update nodename=slurm state=resume   # if the node is DOWN/DRAIN
```

| Symptom | Cause / fix |
| --- | --- |
| `docker compose logs` stops before "ready" | the log ends with `startup failed` and the last Slurm log lines; most often the container lacks memory: keep `SLURM_MEMORY_MB` about 500 MB below `mem_limit` |
| job `FAILED` at once, empty log | the job's stdout path isn't writable by `catena` |
| `catena check` → API not served | set `api_version` in `~/.catena/conf.yml` to one of the listed versions |
| shell scripts fail with `\r` errors on Windows | the checkout converted line endings; `.gitattributes` prevents this for new clones (`git add --renormalize .` fixes an old one) |

## Clean up

`docker compose down` removes the container and keeps the volumes (runs, Lux data,
the catena venv). `docker compose down -v` removes those too; `docker image rm
catena-dev-slurm:23.11 catena-dev-slurm:25.11` frees the images.
