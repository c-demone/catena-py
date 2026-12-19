# Remote execution
---

catena can run on your laptop, a desktop or a server that is **not** part of the
cluster, and submit pipelines to the cluster through its REST API. Nothing of catena
needs to run on the cluster except the jobs themselves.

![From your machine, catena reaches the cluster only through slurmrestd](images/diagrams/remote-light.svg#only-light)
![From your machine, catena reaches the cluster only through slurmrestd](images/diagrams/remote-dark.svg#only-dark)

What happens on a remote run:

- Your scripts are read on your machine and **sent with the job**. Scripts that
  already live on the cluster run in place (`cluster:/path`, [below](#scripts)).
- The rest of the project's files go too, as the run's [code snapshot](snapshots.md),
  and jobs start in the run's copy of it on the cluster. Logs and Lux data go to the
  profile's **`work_dir`** unless you set them elsewhere.
- Each job runs in a **login shell** on the compute node, so it gets your normal
  cluster environment (`~/.bash_profile`, `/etc/profile.d`). Your machine's `PATH`,
  `HOME` and other variables are **not** sent; only the job's `env_extra` and Lux
  variables are.
- `env_modules` are loaded **on the compute node** by the job.

## Setup, once

### On the cluster

| | What | Who |
| --- | --- | --- |
| 1 | slurmrestd running with JWT authentication (`AuthAltTypes=auth/jwt` in `slurm.conf`) | admin |
| 2 | slurmrestd reachable from your machine: over HTTPS (usually behind a reverse proxy), or from a login node you can `ssh` to | admin |
| 3 | You can get a token: `scontrol token lifespan=604800` on a login node works for your account | admin, then you |
| 4 | A work folder of yours: `mkdir -p ~/catena` (it must exist: Slurm can't write logs to a missing folder) | you |
| 5 | Only for jobs with Lux `outputs`: Python 3 with catena's `lux` package (below) | you |

For step 5, on a login node:

```console
$ python3 -m pip install --user "catena[lux] @ git+https://github.com/c-demone/catena-py@v0.3.0"
$ python3 -m lux --help        # must work in a login shell
```

This seals the outputs a job writes. Your scripts also need their own libraries on
the cluster (pyarrow, polars, R packages…), as they would without catena: load them
with `env_modules` or install them for your account.

### On your machine

```console
$ pip install "catena[lux] @ git+https://github.com/c-demone/catena-py@v0.3.0"
```

Add a profile to `~/.catena/conf.yml` (`%USERPROFILE%\.catena\conf.yml` on Windows):

=== "Direct HTTPS"

    ```yaml
    clusters:
      hpc:
        api_host: slurm-rest.example.org
        api_proto: https
        api_port: '443'
        api_version: '0.0.40'
        auth: token
        work_dir: /home/chris/catena        # step 4, an absolute path on the cluster
        # tls_verify: ~/certs/site-ca.pem   # if the site uses its own CA
    ```

=== "Through an SSH tunnel"

    ```yaml
    clusters:
      hpc:
        api_host: slurm-head        # as seen from the login node
        api_port: '6820'
        api_version: '0.0.40'
        auth: token
        work_dir: /home/chris/catena
        ssh_tunnel: chris@login.example.org
    ```

    catena runs `ssh -N -L …` for you and closes it when it exits. `ssh_tunnel`
    takes anything `ssh` accepts, including a `Host` from `~/.ssh/config`. It must
    work **without a password prompt**: use a key with `ssh-agent`. The tunnel
    encrypts the traffic, so `api_proto` stays `http`.

Then log in with a token and check the connection:

```console
$ ssh login.example.org scontrol token lifespan=604800 | catena login hpc --stdin
✔ saved for hpc: keychain, Slurm user chris, expires 2026-12-10 19:02
$ catena check --cluster hpc
✔ credentials: keychain, Slurm user chris, expires 2026-12-10 19:02
✔ connected to https://slurm-rest.example.org:443
✔ controller slurm-head: UP
✔ API v0.0.40 is served (available: 0.0.40, 0.0.39)
```

Tokens and `catena login` are explained in [Clusters & credentials](clusters.md).

## Running

```console
$ catena run pipeline.yml --cluster hpc --wait
╭──────────────────────────────────────────────────────────────╮
│ run 20261203-191502-a1b2c3 · data in /home/chris/catena/lux/… │
│ logs in /home/chris/catena (<run>.<job>.<id>.out)             │
╰──────────────────────────────────────────────────────────────╯
```

`--cluster` overrides the manifest's `cluster_profile`, so one manifest runs on
the login node (`auth: scontrol`) and from your laptop (a remote profile) alike.
`catena status <run> --watch` and `catena show <run>` work the same from your machine. To read logs and the job driver's events from there too, give the profile an `ssh_files: you@login-node` target (an `ssh_tunnel` counts); see [Job monitor](monitor.md#remote-runs).

### Where things go

| | default with a remote profile | change it with |
| --- | --- | --- |
| job working directory | the run's copy of the project: `<lux_root>/<run>/_catena/code` ([code snapshots](snapshots.md)) | `current_directory` in the job's options |
| stdout / stderr | `work_dir/<run>.<job>.<slurm id>.out` / `.err` | profile `log_dir` (must exist), or `standard_out` / `standard_error` |
| Lux data | `work_dir/lux/<run>/<job>/<output>` | `lux_root` in the manifest or `--lux-root` |

All of these are paths **on the cluster** and must be absolute (`/home/…`, not
`~/…`).

### Scripts

| `job_script:` | what runs |
| --- | --- |
| `clean.py` (a file next to the manifest) | read on your machine and sent with the job; it must be self-contained |
| `cluster:/home/chris/models/train.py` | the file on the cluster, run in place with `python3` |
| `cluster:~/models/fit.R` | `~/` is your home on the cluster; `.R` runs with `Rscript` |
| `cluster:bin/solver` | relative to the job's working directory; no known extension → run as an executable |

Interpreters by extension: `.py` python3, `.R` Rscript, `.jl` julia, `.sh` bash,
`.js` node, `.pl` perl, `.m` `matlab -batch`. `command:` replaces the interpreter
(`command: mpirun -n 4 python3`), and `job_script_args` are passed on.

Since v0.8 the rest of your project goes too, as the run's
[code snapshot](snapshots.md), and jobs start in the run's copy of it, so a script can
import your other files by relative path. Code that only exists on the cluster still
works with `cluster:` paths.

### Environment

- `env_extra` values are set in the job after the login profile. A value starting
  with `:` is appended to the cluster's value (`PYTHONPATH: ":/home/chris/lib"`),
  one ending with `:` is prepended.
- `env_modules: [R/4.3, gcc/12]` runs `module load` on the compute node (Lmod or
  Environment Modules). If a module can't be loaded the job fails with exit code 4
  and says why in its `.err` file.
- Keep `~/.bash_profile` quiet and non-interactive: it now runs at the start of
  every job.

### Logs on a team server: your own ssh key

A team server reads logs over ssh too. With the profile's `ssh_files` alone it connects
with the server's own key and account. To have it read your runs' files **as you**, so
the cluster's file permissions apply, give it a key of your own:

1. Make one: `POST /api/v1/me/ssh-keys/<cluster>` (catena-app: your account page). The
   server keeps the private half in its credential vault and shows you the public half.
2. Add the line it returns to `~/.ssh/authorized_keys` on the cluster's login node. It
   starts with `restrict`, so the key can't forward ports or open a terminal; catena
   only runs `cat` and `ls` with it.
3. If your login differs from the profile's, set your own `ssh_files`, e.g.
   `{user}@login.hpc.example` (`PUT /api/v1/me/clusters/<cluster>`, see
   [Clusters](clusters.md#on-a-team-server-profiles-in-the-run-store)). `{user}` is your
   cluster account.

From then on your runs' logs and events are read with your key, whoever opens them.
`DELETE /api/v1/me/ssh-keys/<cluster>` removes it; `POST` again replaces it. Making and
removing keys is recorded in the [audit log](audit.md).

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `no token for profile 'hpc'` | `catena login hpc`, or set `CATENA_TOKEN_HPC` |
| `the token for 'hpc' … expired` | get a new token on the cluster and `catena login hpc` again |
| `the cluster's TLS certificate isn't trusted` | set `tls_verify` to your site's CA bundle (`.pem`) |
| `ssh tunnel to … failed: Permission denied` | `ssh <target>` must work without a prompt: add your key to `ssh-agent` |
| job `FAILED` at once, no `.out` file | `work_dir` / `log_dir` doesn't exist on the cluster, or isn't writable |
| `catena: module load failed` in the `.err` file | the module name, or no module system on the compute nodes |
| `catena: output 'x' was declared but never written` | the script didn't write `$LUX_OUT_X`, or `python3 -m lux` isn't available on the cluster |
| `work_dir must be an absolute path on the cluster` | use `/home/you/…`, not `~/…` |

## Try it with the test cluster

The [test cluster](development/test-cluster.md) works as a remote cluster on your
own machine: slurmrestd is on `127.0.0.1:6820` and `/home/catena/catena` is ready
as a work folder.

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
$ catena run example/pipeline.yml --cluster dev-remote --wait
```

On Windows PowerShell, run the token command, copy the token and use
`catena login dev-remote` to paste it.
