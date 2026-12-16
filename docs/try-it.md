# Try it on your laptop
---

catena comes with a small Slurm cluster that runs in Docker, so you can try everything on
this site without access to a real cluster: submit pipelines, watch them in
`catena monitor`, drive them through `catena serve`, and run catena from your own machine
the way you would against a remote cluster.

| | |
| --- | --- |
| Needs | Docker Desktop (macOS, Windows with WSL 2) or Docker Engine + compose (Linux); about 300 MB of disk |
| Size | capped at 2 CPUs and 2 GB of RAM; ~60 MB idle |
| Slurm | 23.11 (REST API v0.0.40) by default, or 25.11 (v0.0.41–0.0.44) |
| Inside | `slurmctld`, `slurmd`, `slurmrestd` with JWT auth, accounting (`slurmdbd` + MariaDB), catena installed from your checkout, profile `dev` |
| Reachable at | slurmrestd on `127.0.0.1:6820` |

It is a local test box: the container runs privileged, so never start it on a shared or
public host. How it's built is in [Development → Test cluster](development/test-cluster.md).

## 1. Start the cluster

```console
$ git clone https://github.com/c-demone/catena-py && cd catena-py/dev/slurm
$ docker compose up -d --build     # the first start builds the image (~2 minutes)
$ docker compose logs -f           # wait for "ready: jobs run as 'catena'", then Ctrl-C
```

## 2. Run a pipeline on it

Open a shell on the cluster as the `catena` user. Your checkout is mounted at `/data`, so
edits you make on your machine show up immediately.

```console
$ docker compose exec -it -u catena slurm bash -l
catena@slurm:~$ catena check --cluster dev
✔ controller slurm: UP
✔ API v0.0.40 is served (available: 0.0.40)
catena@slurm:~$ bash /data/dev/slurm/run-example.sh     # check, plan and run the 3-job example
```

The example passes data from Python to Python to bash through [Lux](lux.md). Its output
lands in `~/lux/<run id>/`:

```console
catena@slurm:~$ catena runs
catena@slurm:~$ catena show latest           # timeline, nodes, CPU time
catena@slurm:~$ catena logs latest report    # a job's output
```

## 3. Watch a run live

`demo.yml` is five jobs that keep the CPUs busy for a couple of minutes, with an
`afterany` dependency, so the monitor has something to show:

```console
catena@slurm:~$ catena run /data/dev/slurm/example/demo.yml && catena monitor
```

The graph view shows the DAG with a spinner on running jobs; select a job with the arrow
keys to see its CPU and memory graphs and the node's load. `j` switches to the jobs table,
`t` toggles light and dark, `q` quits. See [Job monitor](monitor.md) for everything else.

## 4. Use it from your own machine

This is how catena runs against a real cluster from a laptop: over slurmrestd, with a
token. Install catena on your machine (`pip install -e ".[all]"` in your checkout), then
add a profile:

```yaml
# ~/.catena/conf.yml
clusters:
  dev-remote:
    api_host: 127.0.0.1
    api_version: '0.0.40'
    auth: token
    work_dir: /home/catena/catena
```

```console
$ cd dev/slurm
$ docker compose exec slurm scontrol token username=catena lifespan=86400 \
    | catena login dev-remote --stdin
$ catena check --cluster dev-remote
$ catena run example/pipeline.yml --cluster dev-remote --wait
```

The token lasts a day; run the `login` line again when `catena check` says it has expired.
On Windows PowerShell, run the `scontrol` command, copy the token, and paste it into
`catena login dev-remote`. More in [Remote execution](remote.md#try-it-with-the-test-cluster).

From there `catena serve` works too: start it on your machine and open
<http://127.0.0.1:8765/api/v1/docs>; the token is in `~/.catena/serve.json`
([HTTP API](serve.md)).

!!! note "Job graphs from your machine"
    The monitor's CPU and memory graphs come from files the jobs write on the cluster, read
    over ssh. The test cluster doesn't run sshd, so from your machine those graphs stay empty;
    the DAG, states, node load and accounting all work. Run `catena monitor` inside the
    container to see the graphs.

## 5. Stop, reset, switch versions

| To | Run (in `dev/slurm`) |
| --- | --- |
| Stop, keeping everything | `docker compose stop`, later `docker compose up -d` |
| Remove the container, keep runs and the catena install | `docker compose down` |
| Start from scratch | `docker compose down -v` (deletes runs, Lux data and the accounting database) |
| Use Slurm 25.11 | `SLURM_BASE=ubuntu:26.04 SLURM_TAG=25.11 docker compose up -d --build` |
| Leave accounting out (~150 MB less) | `SLURM_ACCOUNTING=0 docker compose up -d --build` |

Use the same `SLURM_*` variables with every `docker compose` command for that cluster, or
put them in a `.env` file next to `compose.yml`. With Slurm 25.11, set `api_version` in
your own profile to one of the versions `catena check` lists.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `docker compose logs` never says `ready` | look for the first error in the log; `docker compose down && docker compose up -d` restarts cleanly. On Linux, check cgroup v2 is in use (`stat -fc %T /sys/fs/cgroup` prints `cgroup2fs`) |
| port 6820 already in use | another cluster or slurmrestd is running: `docker ps`, stop it |
| `catena check` says the token expired | run the `login` line in step 4 again |
| jobs stay `PENDING` | `docker compose exec slurm sinfo`: the node should be `idle`; asking for more than 2 CPUs or 1.5 GB keeps a job pending forever |
| `catena monitor` draws garbage | open the shell with `-it` (as in step 2) so it has a terminal |
| peak memory is empty in `catena show` | expected in the container: Slurm can't sample memory there; on a real cluster it can. The monitor's live memory graph still works |
| the image build fails fetching an Ubuntu package (404) | Ubuntu's mirror is mid-update: wait a while and build again |
