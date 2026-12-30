# HTTP API (`catena serve`)
---

`catena serve` is catena's backend as an HTTP API. catena-app, the VS Code extension
and your own tools use it; the CLI and `catena monitor` read the same run store
directly. It covers clusters, manifests, runs, the job monitor, live updates and
code-server sessions.

```console
$ pip install "catena[serve] @ git+https://github.com/c-demone/catena-py@v0.8.0"
$ catena serve
╭──────────────────────────────────────────────────────────────╮
│ catena serve 0.5.0 on http://127.0.0.1:8765                  │
│ API docs http://127.0.0.1:8765/api/v1/docs                   │
│ token and address for local clients in ~/.catena/serve.json  │
╰──────────────────────────────────────────────────────────────╯
```

The interactive API reference (Swagger UI) is at `/api/v1/docs`, and the OpenAPI
schema at `/api/v1/openapi.json`.

## Access

By default `catena serve` listens on `127.0.0.1` only and requires a **bearer token**,
new each start unless you pass `--token`. It writes the address and token to
`~/.catena/serve.json` (readable by you only), which is how catena-app and the VS Code
extension find a running server.

```console
$ TOKEN=$(python -c 'import json,os;print(json.load(open(os.path.expanduser("~/.catena/serve.json")))["token"])')
$ curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/api/v1/runs
```

Browsers' `EventSource` can't send headers, so `?token=` works too. `--cors ORIGIN`
allows a web page from that origin to call the API. Serving on a network address
needs a token; for many users with single sign-on, see
[Multi-user servers](#multi-user-servers).

## Endpoints

All under `/api/v1`.

| | Endpoint | |
| --- | --- | --- |
| **Server** | `GET /health` | version and loaded plug-ins; no token needed |
| | `GET /auth` | how to sign in (`token`, or the identity provider); no token needed |
| **You** | `GET /me` | the signed-in user: name, Slurm user, roles |
| | `GET /me/credentials` | clusters that need your own Slurm token, and whether one is stored |
| | `PUT /me/credentials/{cluster}`, `DELETE …` | store (`{"token": "…"}`) or remove your token |
| | `GET` / `POST` / `DELETE /me/ssh-keys/{cluster}` | your own ssh key for reading your logs on a cluster ([details](remote.md#logs-on-a-team-server-your-own-ssh-key)) |
| | `GET` / `PUT /me/clusters/{name}` | your own `work_dir`, `log_dir`, `ssh_files`, `ssh_tunnel` for a shared profile ([team servers](clusters.md#on-a-team-server-profiles-in-the-run-store)) |
| **Audit** | `GET /audit` | who did what, newest first; admins only on a team server ([audit log](audit.md)) |
| **Clusters** | `GET /clusters` | profiles from `~/.catena/conf.yml` (or the run store on a team server) and whether a sign-in is stored (no secrets) |
| | `POST /clusters`, `PUT` / `DELETE /clusters/{name}` | add, replace, remove a profile ([Clusters](clusters.md#managing-clusters-from-catena-app-or-the-api)); admins only on a team server |
| | `POST /clusters/test`, `POST /clusters/{name}/test` | the step-by-step connection test, before or after saving |
| | `PUT` / `DELETE /clusters/{name}/token` | keep or forget a cluster's token in the keychain |
| | `GET /clusters/{name}/check` | credentials, controller, API versions (`catena check`) |
| | `GET /clusters/{name}/partitions` | partitions, nodes, state, time limit |
| | `GET /clusters/{name}/nodes` | every node's CPU load and memory now (`?partition=`) |
| **Manifests** | `POST /manifests/validate` | `{ok, jobs, dependencies}` or `{ok: false, error}` |
| | `POST /manifests/plan` | graph JSON, run order, cluster, lux root |
| | `POST /manifests/to-graph` | YAML → [graph JSON](#graph-json) |
| | `POST /manifests/to-yaml` | graph JSON → YAML |
| **Runs** | `GET /runs` | recent runs, newest first, with how many jobs completed (on a multi-user server: yours). Runs still marked running are checked with their cluster first (`?refresh=false` skips that) |
| | `POST /runs` | submit; returns the run summary |
| | `GET /runs/{id}` | summary, DAG with live states, timeline (`?refresh=false` for stored data only) |
| | `POST /runs/{id}/cancel` | cancel every unfinished job |
| | `POST /runs/{id}/retry` | a new run of what didn't complete and everything after it; completed jobs are `REUSED` ([how](operations.md#retry-from-the-failed-step)) |
| **Monitor** | `GET /runs/{id}/timeline` | one row per job: times, node, exit, CPU, peak memory |
| | `GET /runs/{id}/events` | `?job=`, `?after=<event id>` for new ones only |
| | `GET /runs/{id}/jobs/{job}` | details, dependencies, inputs, outputs, log paths |
| | `GET /runs/{id}/jobs/{job}/logs` | text; `?stream=err`, `?offset=` for new text only, `?task=` for one task of a [job array](arrays.md) |
| | `GET /runs/{id}/jobs/{job}/metrics` | the job's resource samples (CPU, memory, GPU) and allocation; `?after=<ts>` for new ones |
| | `GET /runs/{id}/outputs` | every Lux output: sealed, kind, rows, schema |
| | `GET /runs/{id}/outputs/{job}/{output}/preview` | first rows of a table (`?rows=`) |
| **Live** | `GET /runs/{id}/stream` | server-sent events while the run is live |
| | `GET /runs/{id}/jobs/{job}/logs/stream` | log text as it's written |
| **Sessions** | `GET /sessions`, `POST /sessions` | [code-server on the cluster](#code-server-sessions) |
| | `GET /sessions/{id}`, `POST /sessions/{id}/connect`, `DELETE /sessions/{id}` | state, URL, stop |

A manifest is given as `{"path": "/path/to/pipeline.yml"}` (a file on the machine
running `catena serve`) or `{"yaml": "...", "base_dir": "/folder/with/scripts"}`. Text is checked from a private
temporary folder (nothing is written into `base_dir`); its relative paths resolve against `base_dir`.
`cluster` uses another profile, like `--cluster` on the command line. `POST /runs` also takes
`partition`, used for every job that doesn't name its own (like `--partition`).

## As catena-app's sidecar

catena-app starts its own `catena serve` and needs to know when it's up and where:

```console
$ catena serve --port 0 --ready-json
{"event": "ready", "url": "http://127.0.0.1:53817", "api": "http://127.0.0.1:53817/api/v1", "token": "…", "version": "0.7.2", "plugins": []}
```

`--port 0` takes any free port; `--ready-json` prints that one line on stdout once the
server accepts connections, and sends logs to stderr only. The app's installers carry a
frozen catena built for each OS (`catena-sidecar-<version>-<os>-<arch>` on every
release), so users install nothing else.

## Multi-user servers

One `catena serve` can serve a whole team: the hosted web app of the
[enterprise edition](enterprise.md) runs on it. The open-source server has the plug-in points; the enterprise plug-in
(`catena-enterprise`) adds single sign-on, users and roles, an encrypted vault for
per-user Slurm tokens and a Postgres run store. Installed plug-ins load when
`catena serve` starts (`--no-plugins` to skip them; `GET /health` lists them).

What changes when a plug-in makes the server multi-user:

- **Sign-in.** Every request carries the user's token from the identity provider
  instead of the desktop token; `GET /auth` tells clients where to sign in.
- **Ownership.** Runs and code-server sessions belong to whoever started them. Users see
  their own; users with the `admin` role see everyone's.
- **Slurm identity.** Each cluster profile's [`identity`](clusters.md#multi-user-servers-identity)
  decides whether jobs run as the signed-in user (by impersonation or with their own
  token) or as a shared account.
- **The server's filesystem stays out of reach.** Only remote profiles run, so jobs
  write on the cluster as their user. `?config=` and `name@config` are refused (the
  server's own cluster configuration applies), and manifest paths and `base_dir` must be
  inside the user's workspace folder, if the server has one; otherwise send manifests as
  `yaml`.
- **Limits.** A plug-in can give each user [submit limits](#submit-limits): the clusters
  and partitions they may use, the most one job may ask for, and how far automatic
  tuning may go.

### Submit limits

On a multi-user server, `POST /runs` and `POST /runs/{id}/retry` check the signed-in
user's limits once the manifest's jobs are built (so `partition` and `optimize: auto`
are counted) and before anything reaches Slurm. A submit over them gets HTTP 403 naming
every job and value that's over, and nothing is submitted. `GET /me` returns the user's
`limits` (null for none), so catena-app can show them.

| limit | what it checks |
| --- | --- |
| `clusters` | the cluster profiles the user may run on |
| `partitions` | the partitions their jobs may name. A job that names none is refused, since the cluster's default isn't known until Slurm picks it |
| `max.cpus`, `max.memory_mb`, `max.time_minutes` | the most one job (or array task) may ask for. With a memory or time limit, jobs must set `memory_per_node` / `memory_per_cpu` and `time_limit` |
| `max.nodes`, `max.gpus` | nodes (the top of a range), and GPUs from `gres` or `tres_per_*` |
| `optimize` | bounds for automatic tuning, in the shape of a profile's `optimize_limits`; tuning stays inside both |

A plug-in sets `POLICY['limits']` to a function from the signed-in `Principal` to a
`catena.limits.Limits`, or None for no limits. catena-enterprise maps roles to limits.

Writing a plug-in: an entry point in the `catena.plugins` group whose object is
`setup(app)`. It can set `app.state.authenticator` (a `catena.identity.Authenticator`),
call `catena.identity.set_vault()`, set `catena.server.app.POLICY['workspaces']`
(`/srv/catena/{user}`) and `POLICY['limits']`, and add routes with `app.state.secured` as their dependencies. A
run store for another database registers under `catena.stores` by URL scheme and is
picked with `CATENA_STORE=<url>`. A plug-in with tables of its own adds its migrations to
its store's `MIGRATIONS`, under a component name of its own (`catena.migrations`
explains the rules).

## Webhooks

`catena serve` checks unfinished runs that have [webhooks](notifications.md) every 60
seconds (`--watch SECONDS`; `--watch 0` turns it off), so they're sent when the run
ends even if no client is watching. `${VAR}` in a webhook URL is read from the
server's environment. On a team server each run is checked as the user who started
it, when the sign-in plug-in can name that user.

## Several replicas

A team server can run as two or more replicas behind a load balancer, all on one run
store (Postgres) with cluster profiles in it (`CATENA_CLUSTERS=store`, see
[Clusters](clusters.md#on-a-team-server-profiles-in-the-run-store)):

- **One watcher.** Every replica starts the webhook watcher, but only the one holding
  its lease in the run store works. The lease is renewed every 10 seconds and lasts 30,
  whatever `--watch` is, so if that replica stops another takes over within about 40
  seconds and looks at the runs straight away. A webhook is sent once either way.
- **Streams resume.** Run streams number their `event`s with the event's id, and log
  streams number theirs with how much of the log has been sent. A client that
  reconnects, to the same replica or another, sends `Last-Event-ID` (browsers'
  `EventSource` does this by itself) or `?after=`, and gets only what it missed.
- **Upgrades roll.** See [Upgrading the run store](#upgrading-the-run-store).

## Upgrading the run store

The run store's tables change by numbered migrations, and the store records the ones it
has applied (table `schema_migrations`). `catena migrate` applies whatever is pending;
`--status` lists them all, and `--check` exits 1 if any are pending, changing nothing.

```console
$ catena migrate
✔ applied catena 4 (tables made before migrations)
✔ applied catena 5 (organisation id)
✔ applied catena 6 (index runs by time)
✔ applied catena 7 (insights)
run store up to date (sqlite /home/alice/.catena/catena.db)
```

When they run depends on `CATENA_MIGRATE`:

| `CATENA_MIGRATE` | what a catena process does when it opens the store |
| --- | --- |
| `auto` (default) | applies pending migrations first. One server, Docker Compose or systemd: upgrading is starting the new version |
| `check` | refuses to start if any are pending, and says to run `catena migrate` |
| `off` | doesn't look |

With several replicas, run `catena migrate` once with the new version (on Kubernetes, a
Job before the rollout) and give the replicas `CATENA_MIGRATE=check`, so none serves
from a schema it doesn't expect. The replicas can also be left on `auto`: when several
start at once, each migration is applied by one of them while the others wait.

Migrations only add (tables, columns with a default, indexes), so the previous release
keeps working on the new schema while the rollout replaces its replicas. A database made
by catena 0.8 or earlier is brought in by the first migration, in place.

Every table that holds a team's data has an `org_id` column, `default` on a self-hosted
server. It's there so a hosted catena with several organisations can come later without
rewriting the tables; nothing reads it yet.

## Live updates

`GET /runs/{id}/stream` polls the cluster (every `--poll` seconds, default 5) and
sends server-sent events until every job has finished:

| event | data |
| --- | --- |
| `state` | `{"job": "clean", "state": "RUNNING"}`: a job changed state |
| `event` | any new run event, the job driver's included ([event list](monitor.md#catena-events)) |
| `run` | the run summary with counts per state |
| `warning` | `{"message": ...}`: the cluster couldn't be reached this time |
| `end` | `{"status": "COMPLETED"}`: the stream ends |

`event`s carry an `id:`; reconnecting with `Last-Event-ID` (or `?after=<id>`) skips
the ones already received. `GET /runs/{id}/jobs/{job}/logs/stream` sends `log` events
whose `id:` is the length of the log sent so far, and resumes the same way.

```js
const src = new EventSource(`${url}/api/v1/runs/${id}/stream?token=${token}`);
src.addEventListener("state", (e) => console.log(JSON.parse(e.data)));
src.addEventListener("end", () => src.close());
```

## Graph JSON

The format the visual editor works in, converted to and from manifest YAML by
`/manifests/to-graph` and `/manifests/to-yaml` (and `catena.graph` in Python).
Published under Apache-2.0 so any tool can read and write it.

```json
{
  "version": 1,
  "manifest": {"version": 1.0, "cluster_profile": "dev"},
  "nodes": [
    {"id": "clean", "data": {"job_script": "scripts/clean.py", "outputs": {"rates": {"kind": "table"}}},
     "position": {"x": 0, "y": 0}},
    {"id": "stats", "data": {"job_script": "scripts/stats.py"}}
  ],
  "edges": [
    {"id": "clean.rates->stats.rates", "source": "clean", "sourceHandle": "rates",
     "target": "stats", "targetHandle": "rates", "kind": "data"}
  ]
}
```

Dependency edges (`afterok`, `afterany`, …) come from `dependencies`, data edges
(`kind: data`, output → input) from `inputs`. A data edge implies `afterok`, as in a
manifest. Node positions are kept in the YAML under a top-level `ui:` key, which
catena ignores when running. YAML anchors are written out expanded.

## TypeScript client

`clients/typescript` in the repository is `@c-demone/catena-client`: types generated
from the OpenAPI schema plus a small typed client.

```ts
import { Catena } from "@c-demone/catena-client";

const catena = new Catena({ url: "http://127.0.0.1:8765", token });
const { run, dag, timeline } = await catena.run("latest");
const stop = catena.watch(run.run_id, {
  state: ({ job, state }) => console.log(job, state),
  end: ({ status }) => console.log("run", status),
});
```

## code-server sessions

For working next to the data on the cluster: catena starts
[code-server](https://github.com/coder/code-server) as a Slurm job and tells you how to
reach it. (The default workflow is code-server on your own machine, with catena and
Lux handling the cluster; see the roadmap.)

```console
$ catena session start hpc --folder /home/chris/project --hours 4 --cpus 4 --memory 16G
✔ session 3600079f submitted as Slurm job 5 (port 20005) · password DfjbyQs7…
$ catena session list
$ catena session connect 3600079f
✔ open http://127.0.0.1:53817 · password DfjbyQs7…
$ catena session stop 3600079f
```

- **On the cluster:** `code-server` must be on `PATH` in a login shell, or loaded with
  `--module code-server/4.x`. Ask your admins, or install it for your account
  (`curl -fsSL https://code-server.dev/install.sh | sh -s -- --method standalone`).
- **Port:** 20000 + (Slurm job id % 20000), so catena knows it without reading anything
  from the node.
- **Password:** random per session, shown when it starts and kept in the OS keychain.
  It reaches the job through its environment.
- **Reaching it:** from the cluster's network (`catena serve` or the CLI on a login
  node) the URL is `http://<node>:<port>`. From your machine (a remote profile)
  `connect` opens an ssh tunnel through `ssh_files` / `ssh_tunnel`; compute nodes must
  be reachable from that login node.

The same operations are under `/api/v1/sessions`.
