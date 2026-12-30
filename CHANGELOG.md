# Changelog

## Unreleased

### Added
- Submit limits on a multi-user server: a sign-in plug-in can give each user the clusters and partitions they may use, the most one job may ask for (CPUs, memory, time, nodes, GPUs) and bounds for automatic tuning. Submits and retries over them are refused with HTTP 403 before anything reaches Slurm; `GET /me` shows them ([HTTP API: submit limits](https://c-demone.github.io/catena-py/serve/#submit-limits))
- `$CATENA_TOKEN_<PROFILE>_FILE`: a profile's token from a mounted secret (Kubernetes, Azure Key Vault, HashiCorp Vault), read again when the file changes and as the token nears expiry ([Clusters](https://c-demone.github.io/catena-py/clusters/))
- A run on this machine can read a sample of a remote run's outputs: `catena run … --cluster local --only JOB --from-run RUN --sample [MB]` copies each output the local jobs read over ssh (a table's first files, up to 64 MB per output; a blob whole), seals it under `<lux root>/_samples/`, and records a `sampled` event, so a step can be tried here against real upstream data ([Run on your machine](https://c-demone.github.io/catena-py/local/#against-a-sample-of-a-remote-runs-outputs))
- Insights: `catena insights` and `GET /pipelines/{p}/insights` show, per job of a pipeline over its recent runs, the CPUs, memory and time it asked for against what it used, its queue wait, core-hours and how it ended, with recommendations for the next run: memory (p95 peak plus 20%), time limit (p95 elapsed plus 30%), CPUs (efficiency under 50%), partition, array parallelism and reusing unchanged work. A job's history stops where its code or input size changed. `optimize: auto` in the manifest applies the memory, time and CPU recommendations at submit, within the cluster profile's `optimize_limits` and never below the highest peak seen; a job that then runs out of memory or time pauses it for that job. Each change is a `tuned` event, kept in the run store, never in the manifest; `--apply`, `--reset` and `--resume` (and the same API calls) change it by hand. Also in `catena mcp` (`list_pipelines`, `pipeline_insights`) and the TypeScript client. Migration catena 7 adds what it needs ([Insights](https://c-demone.github.io/catena-py/insights/))
- Manifests can set `name:`, which insights group runs by (default: the manifest's path)
- `lux.get_table(name, to="pandas")`: a pandas DataFrame with Arrow-backed columns, which keeps every type through a round trip. docs/lux.md has a new table of what each library changes on the way (test plan E3)
- `catena-bench` (`bench/`), the harness for the test plan booklet: seeded pipelines in catena, `sbatch`, Snakemake and Nextflow formats (`catena-bench gen dag`), a results folder with the cluster's manifest (`env`), runs that interleave the tools with an empty queue and time how fast Slurm accepts each pipeline (`run`), and the plan's pass rules judged with bootstrap intervals (`check`). It is a separate package and starts with E1 (faults during submission: catena killed, an answer lost, slurmrestd unreachable, the controller restarted), E2 (submitting and watching), E4 (retries, reuse and code snapshots), E5 (job arrays and sweeps), E6 (the API and live streams under load), E7 (a team server losing a replica), E3 (the Lux hand-off between languages, and what sealing costs) and E10 (Insights' recommendations against an answer key, and `optimize: auto` replayed); the other experiments follow ([Testing: the test plan's harness](https://c-demone.github.io/catena-py/development/testing/#the-test-plans-harness))
- Schema migrations: the run store's tables change by numbered migrations, recorded in `schema_migrations`, so an upgrade knows what it has to do and a team server's replicas can roll to a new version on a shared database. `catena migrate` applies them (`--status`, `--check`). By default a store applies pending ones when it's opened; `CATENA_MIGRATE=check` makes catena refuse to start on a schema that's behind instead, for replicas whose migrations run as a separate step. Databases made by 0.8 and earlier are upgraded in place ([HTTP API: upgrading the run store](https://c-demone.github.io/catena-py/serve/#upgrading-the-run-store))
- Every table that holds a team's data (`runs`, `jobs`, `events`, `sessions`, `clusters`, `audit`, `cluster_overrides`) has an `org_id`, `default` on a self-hosted server, so a hosted catena with several organisations can extend it later

### Removed
- `catena.lockbox` (a secrets store prototype from 2022) and `catena.lib.client`: neither was used, `lockbox` imported a package that doesn't exist, and importing `catena.lib.client` made a `logs/` folder in the current directory. Slurm tokens have been kept in the OS keychain since 0.3, and on team servers in the credential vault ([Clusters](https://c-demone.github.io/catena-py/clusters/))

### Fixed
- `lux.put_table` wrote every incoming batch as its own Parquet row group (80 for a 200 MB table), so it took 2.2 times as long as pyarrow's own writer and wrote files 25% bigger. It now writes whole row groups of up to a million rows: as fast as pyarrow writing the same zstd files, and smaller (test plan E3)
- With several `catena serve` replicas, the webhook watcher's lease lasted three watch intervals and was renewed only when the runs were looked at: with the default `--watch 60`, a replica killed while holding it left webhooks waiting for up to four minutes. The lease now lasts 30 s and is renewed every 10 s whatever the interval, and a replica that takes it over looks at the runs at once (test plan E7)
- `catena serve`'s run streams (`GET /runs/{id}/stream`) waited between looks in the threads the rest of the API answers with, and each stream refreshed its run from the cluster on its own. With 100 streams open on the dev cluster, 260 events reached their streams more than 5 s late and the runs list took 2.4 s (p95). Streams now wait without holding a thread, the streams of one run share one refresh per interval, and log streams wait in threads of their own (test plan E6)
- A run stream could skip an event stored after newer ones with an earlier time (a job driver's, read late): events now go out in id order, the order `Last-Event-ID` resumes from, each once
- The runs list (`catena runs`, `GET /runs`, catena-app's runs page) counted every run's jobs before keeping the newest, so it slowed with the store's history: 1.4 s with 100,000 runs on SQLite, 640 ms on Postgres. It now picks the page of runs first, from a new index on submission time (migration catena 6, applied on start like the others), and takes about 1 ms on SQLite and 2 ms on Postgres at any size (test plan E6)
- Submitting no longer stops, or submits a job twice, when the connection to slurmrestd drops. Each job carries a tag in Slurm's `comment` (`catena:<run>:<job>`, before any comment the manifest sets); when a submit's answer is lost, catena looks for the tag before sending it again, and connection errors and HTTP 502–504 are tried again with a growing wait (5 attempts; `CATENA_SUBMIT_ATTEMPTS`). Found by the test plan's E1: a dropped answer used to stop the run, and `catena retry` then submitted that job a second time
- A run is recorded before its first job is submitted, and each job id as Slurm accepts it, so a `catena run` that is killed half way leaves a run that `catena status` shows and `catena retry` finishes. It used to leave jobs in Slurm that no run knew about
- `catena retry` (and `POST /runs/{id}/retry`) checks the run's jobs with the cluster first, finds a job that was accepted but not yet recorded by its tag, and refuses while jobs are still pending or running (HTTP 409), since retrying then would run them twice. It used to go by the states the run store last saw, so after a `catena run` that stopped early it ran finished jobs again
- Team servers on Postgres: cluster profiles in the run store, users' own cluster settings and the `meta` table read rows by position, which Postgres rows don't allow, so `CATENA_CLUSTERS=store` failed there. They read by column name now
- Team servers on Postgres: `GET /audit` and `catena audit` returned the column names in place of each entry's values
- The tables added in 0.8 (`audit`, `leases`, `clusters`, `cluster_overrides`) kept times as `REAL`, a 4-byte float on Postgres, which rounds a time to about two minutes: audit entries lost their order and leases could look expired. They're `DOUBLE PRECISION` now (catena-enterprise widens existing columns)

### Changed
- Insights count a run that ran out of memory with at least the memory it asked for, and one that timed out with at least its limit. Leaving those runs out made a job that sometimes runs out of memory look smaller than it is. After an out-of-memory end the recommendation is at least the request times 1.25 (`oom_factor`; was 1.5, which test plan E10 found 20% above what a careful reading of the same history sets)
- Code snapshots compress at gzip level 6 (as `git archive` does) instead of 9: a 40 MB, 5,000-file project snapshots in 1.3 s instead of 1.9 s, and one of mostly source in 0.6 s instead of 1.2 s, for an archive a few percent bigger. Snapshot hashes don't change (test plan E4)
- A snapshot over the size limit names only the files that matter (a twentieth of the limit or more) and gives small sizes in KB, instead of listing small files as "0.0 MB"
- When a job can't seal a Lux output, the message says the usual cause: Lux Local seals with the `lux` command or `python3 -m lux`, so a job whose PATH puts a Python without catena first fails there
- Watching a run (`catena run --wait`, `catena status --watch`, `catena serve`'s watcher) asks slurmctld for all of the run's unfinished jobs in one request per poll, instead of one per job. On the dev cluster a 50-job run polled every 10 seconds went from 396 controller requests a minute to 12; a 1,000-job run would have asked about 200 times a second (test plan E2). Jobs slurmctld has already forgotten are still looked up one at a time, from accounting
- Licensing: `catena.identity`, the types plug-ins use for sign-in and credential vaults, is under Apache-2.0 (was AGPL-3.0-only), so a plug-in that only uses the published plug-in interfaces can carry any license. The package metadata lists the AGPL too, and the generated TypeScript types carry their Apache-2.0 header ([Licensing](https://c-demone.github.io/catena-py/license/))
- CI runs the test suite on Postgres too, with catena-enterprise's store, so a store change can't break team servers ([Testing: on Postgres](https://c-demone.github.io/catena-py/development/testing/#on-postgres))

## 0.8.0 – 2026-12-19

### Added
- Code snapshots: every run keeps the code it ran, stored once per version in `<lux_root>/_code/<hash>/` and listed in the run record (`code`) and `catena show`. `.git`, `.gitignore`d files and Lux data are left out. The size limit is configurable: `snapshot.max_mb` in the manifest, else `CATENA_SNAPSHOT_MAX_MB`, else 50 MB; `snapshot.exclude` adds patterns and `snapshot.enabled: false` turns it off. `catena gc` removes snapshots no recorded run uses ([Code snapshots](https://c-demone.github.io/catena-py/snapshots/))
- Lux backends: `lux_backend` on a cluster profile picks where its jobs keep their data, `local` (Lux Local, built in, the default) or `fabric` (Lux Fabric). Both share the manifests, `LUX_*` variables and on-disk format. Lux Fabric isn't supported yet: a profile that asks for it is refused with a clear message before anything is submitted ([Lux: backends](https://c-demone.github.io/catena-py/lux/#backends))
- A partition for a whole run: `catena run --partition NAME` and `partition` in `POST /runs`. It applies to every job that doesn't name its own partition (Slurm clusters; ignored on this computer). TypeScript client: `partitions(cluster)` for `GET /clusters/{name}/partitions`, and `partition` on `RunIn`

- Cluster profiles in the run store: with `CATENA_CLUSTERS=store`, `catena serve` keeps profiles in the run store, so every replica of a team server sees the same ones. `conf.yml` is imported once on first start. Users set their own `work_dir`, `log_dir`, `ssh_files` and `ssh_tunnel` for a shared profile with `GET`/`PUT /me/clusters/{name}`; `GET /clusters` shows them under `mine` ([Clusters](https://c-demone.github.io/catena-py/clusters/#on-a-team-server-profiles-in-the-run-store))
- Several replicas of `catena serve`: the webhook watcher runs on one replica at a time, by a lease in the run store, and another takes over if it stops; team servers now run the watcher too, checking each run as its owner (`Authenticator.principal_for`). Run and log streams resume with `Last-Event-ID` or `?after=` ([HTTP API: several replicas](https://c-demone.github.io/catena-py/serve/#several-replicas))

- Audit log: `catena serve` records every run submitted, retried or cancelled, every cluster, token and credential change, users' own cluster settings and refused admin calls, with who, when and from where. `GET /audit` (admins only on a team server, `format=jsonl` for a SIEM), `catena audit`, and `CATENA_AUDIT_LOG` to append each entry as a JSON line to a file or standard output for a log shipper ([Audit log](https://c-demone.github.io/catena-py/audit/))

- Your own ssh key on a team server: `POST /me/ssh-keys/{cluster}` makes an ed25519 key, keeps the private half in the credential vault and returns an `authorized_keys` line (with `restrict`). Runs' logs and events are then read over ssh with their owner's key and the owner's own `ssh_files` (`{user}@login` works), so the cluster's permissions apply ([Remote execution](https://c-demone.github.io/catena-py/remote/#logs-on-a-team-server-your-own-ssh-key))

- `catena mcp`: catena as read-only tools for AI assistants over the Model Context Protocol (stdio): runs, jobs, logs, events, resource samples, outputs, clusters, and checking or planning a manifest. Uses this machine's catena, or a server's API with `--server` and a token, as that user with their roles. `pip install 'catena[mcp]'` ([AI assistants](https://c-demone.github.io/catena-py/mcp/))

- Previews of a remote run's table outputs: the first data files are copied over ssh (the profile's `ssh_files`, or the owner's own key), up to `CATENA_SAMPLE_MAX_MB` (default 64)

### Changed
- Remote runs: the project's files now reach the cluster with the run's code snapshot, and jobs start in the run's own copy of it (`<lux_root>/<run>/_catena/code`) instead of `work_dir`, so scripts can use the project's other files by relative path. Jobs that set `current_directory` keep it

### Fixed
- `GET /runs/{id}/stream` said a client could reconnect with `Last-Event-ID` or `?after=`, but started from the first event every time. It now skips the events already received
- A manifest sent as text (`{"yaml": …, "base_dir": …}`) was written to a hidden `.catena-api-*.yml` file inside `base_dir` while catena checked, planned or ran it, so editors such as catena-app saw a stray file appear in the project folder. It now goes to a private temporary folder, which is removed afterwards; relative paths in it still resolve against `base_dir`

## 0.7.2 – 2026-12-17

Fixes found while building catena-app. Full change record: [v0.7.2 change record](https://c-demone.github.io/catena-py/changes/v0.7.2/).

### Fixed
- The run store on Postgres (catena-enterprise) failed to start since 0.7.1: the job-array column is called `array`, a reserved word in Postgres. The store's SQL now quotes it; SQLite stores are unaffected
- `GET /runs` checked nothing with the cluster, so a run that finished while nobody watched it stayed `RUNNING` in every list. Runs still marked running are now refreshed first: at most 10, each at most once per poll interval. `?refresh=false` gives the stored rows only
- `GET /runs` sent `remote` as `0`/`1`; it is a boolean again
- `GET /clusters` left out settings such as `user`, `ssh_files` and `log_dir`, so an editor that saved a profile back with `PUT` (which replaces it) dropped them. Every setting as written now comes with the resolved values
- TypeScript client: `RunSummary` said every run has `counts`; lists send `job_count` and `completed` instead (both optional now). `followLogs` takes an `onWarning` callback for the server's warnings, such as a log on the cluster with no way to read it

### Docs
- Roadmap: the hands-on checklist is part of the v0.9 release candidate; v1.0 waits for it

## 0.7.1 – 2026-12-17

Job arrays, containers, the local executor and webhooks. Full change record: [v0.7.1 change record](https://c-demone.github.io/catena-py/changes/v0.7.1/).

### Added
- Job arrays: `array:` (a count, a Slurm range, or parameters to sweep) and `array_parallel:`. Each task gets `CATENA_ARRAY_INDEX`, `CATENA_ARRAY_COUNT`, `CATENA_PARAM_<NAME>` and `CATENA_PARAMS`, and writes its own part of each output; the last task seals the whole output. The array is one node whose state combines its tasks'; `catena status` and the monitor show tasks done, `catena show` lists them, `catena logs --task N` and `?task=N` pick a task's log
- Containers: `container:` runs the script with `apptainer exec` (or `singularity`), with `gpu`, `bind` and `options`; exit 5 when there's no Apptainer
- The local executor: `--cluster local` (or `cluster_profile: local`, or a profile with `backend: local`) runs jobs on this machine under a detached supervisor, with dependencies, arrays, retries, events and measured CPU time and memory; needs no catena config
- Webhooks: `notify:` (`url` with `${VAR}`, `on`, `format: json | slack | discord`), sent once when a run ends; `catena serve --watch` checks unfinished runs that have them
- Run store schema 4: webhooks per run, array size, parameters and task states per job
- The real-Slurm CI example runs a three-task sweep
- TypeScript client: `ArrayTask`, `JobDetails.array_tasks`, `DagNodeData.array`, `task` for logs

## 0.7.0 – 2026-12-17

Day-to-day operations. Full change record: [v0.7.0 change record](https://c-demone.github.io/catena-py/changes/v0.7.0/).

### Added
- `catena cancel RUN`: cancels every unfinished job and ends the run as `CANCELLED`; `Run.cancel()`
- `catena retry RUN`: a new run of what didn't complete and everything after it; completed jobs are `REUSED` and their outputs read in place from the earlier run. `--manifest` if the file moved; `POST /runs/{id}/retry`; `Manifest.retry_of()`
- `catena run --only JOBS --from-run RUN|latest [--downstream]`: run part of a manifest against the outputs of an earlier run, with a clear message when an input isn't available
- Job options `retries`, `retry_delay` and `timeout`: attempts inside the same Slurm job, outputs cleared between them, an `attempt_failed` event for each; a timed-out attempt exits 124
- Run store schema 3: runs record `parent_run`, jobs `reused_from` (upgraded in place)
- TypeScript client: `retry()`, the `REUSED` state, `parent_run`, `reused_from`

### Docs
- New *Guide → Re-running and recovering*
- Every diagram is an SVG drawn in `scripts/diagrams.py`, light and dark; Mermaid is no longer used or configured

## 0.6.2 – 2026-12-17

What catena-app needs from catena. Full change record: [v0.6.2 change record](https://c-demone.github.io/catena-py/changes/v0.6.2/).

### Added
- Managing clusters over the API: `POST /clusters`, `PUT` and `DELETE /clusters/{name}` (written to the server's config, admins only on team servers), and `PUT` / `DELETE /clusters/{name}/token` to keep a cluster's token in the keychain
- The connection test, step by step: `POST /clusters/test` (before saving) and `POST /clusters/{name}/test` report sign-in, slurmrestd, API version (with the one to use if yours isn't served), controller, Slurm account and partitions
- `auth: oidc`: for a slurmrestd that trusts your organisation's identity provider, catena sends the sign-in token itself; on a team server, each user's own sign-in. `oidc_user_claim` picks the Slurm user
- `catena serve --port 0 --ready-json`: any free port and one JSON line with the address and token once it's up, for catena-app's sidecar
- A frozen catena for catena-app on every release: Linux x64, macOS arm64 and x64, Windows x64, each smoke-tested
- TypeScript client: `addCluster`, `saveCluster`, `removeCluster`, `testCluster`, `storeClusterToken`, `forgetClusterToken`, typed `clusters()`

### Docs
- One documentation site for everything: a *catena-app* section (overview, design) next to the guide
- Diagrams redrawn by hand in the design system's colours, light and dark (`scripts/diagrams.py`); Mermaid diagrams use the design system's colours and type
- Clusters: `auth: oidc` and managing clusters from the app or the API; HTTP API: the sidecar

## 0.6.1 – 2026-12-16

Full change record: [v0.6.1 change record](https://c-demone.github.io/catena-py/changes/v0.6.1/).

### Fixed
- Multi-user servers: Slurm accepts an impersonated job for a user it doesn't know and runs it as `nobody`. catena now checks the user's Slurm account through the accounting API first and refuses with a clear message (HTTP 403). Profile `verify_user: auto | always | never`; answers kept for ten minutes

### Docs
- New *How it fits together*: the pieces (catena, the TypeScript client, catena-enterprise, catena-app, the canvas, Lux Fabric), how they connect, three ways to run catena, installing
- New *Guide → Enterprise edition*: what it adds, how sign-in and jobs-as-the-user work, deploying, settings, API

## 0.6.0 – 2026-12-16

Multi-user servers. Full change record: [v0.6.0 change record](https://c-demone.github.io/catena-py/changes/v0.6.0/).

### Added
- `catena.identity`: the signed-in user (`Principal`), and plug-in points for sign-in (`Authenticator`) and per-user Slurm tokens (`CredentialVault`)
- Cluster profiles: `identity: shared | impersonate | per_user` (whose Slurm identity jobs run as on a multi-user server); `{user}` in `work_dir` and `log_dir`
- Runs and code-server sessions record their owner; on a multi-user server users see their own, admins everything
- `catena serve`: loads installed plug-ins (`catena.plugins` entry points, `--no-plugins`); `GET /auth`, `GET /me`, `GET|PUT|DELETE /me/credentials`; a multi-user server runs only remote profiles and refuses `?config=`, `name@config` and paths outside the user's workspace
- Run store: portable SQL, schema 2 (owners, sessions in the store), chosen by `CATENA_STORE` (a path, `sqlite:///…`, or a plug-in's URL such as `postgresql://…`)
- TypeScript client: `authInfo()`, `me()`, `myCredentials()`, `storeCredential()`, `deleteCredential()`, `setToken()`
- The enterprise edition, `catena-enterprise` (commercial, separate package): single sign-on with OpenID Connect, users and roles, an encrypted credential vault, Postgres, a container image

### Changed
- The default catena config is `$CATENA_HOME/conf.yml` (still `~/.catena/conf.yml` unless `CATENA_HOME` is set)

## 0.5.2 – 2026-12-16

Patch release. Full change record: [v0.5.2 change record](https://c-demone.github.io/catena-py/changes/v0.5.2/).

### Fixed
- `catena serve` left `~/.catena/serve.json` behind with a dead token when it stopped; it now removes the file on exit, unless another `catena serve` has rewritten it since
- `catena monitor` could raise an error on exit when the spinner timer fired during shutdown

### Docs
- New *Guide → Try it on your laptop*: the Docker Slurm test cluster from start to finish (run a pipeline, watch it in `catena monitor`, use it from your machine, `catena serve`, stop and reset, Slurm 25.11, troubleshooting)
- Lux: Lux Local (built in, single site, no daemon) and Lux Fabric (the Rust Lux, optional); the roadmap no longer makes 1.0 wait for the Rust Lux
- Roadmap: hands-on validation, demos and a docs pass at the end of v0.6; docs finalized in v0.9
- Development setup installs every extra (`.[all]`, `poetry install --all-extras`), so the `catena serve` and `catena monitor` tests run instead of being skipped; the testing page drops its stale test count
- Job monitor: remote runs need `ssh_files` for the job's CPU, memory and GPU graphs; the DAG, node panel and accounting work without it

## 0.5.1 – 2026-12-04

The monitor's graph view and live resource use. Full change record: [v0.5.1 change record](https://c-demone.github.io/catena-py/changes/v0.5.1/).

### Added
- `catena monitor` graph view (`g`, the default): the DAG as boxes in state colours, a spinner on running jobs, solid and dashed edges, long edges routed below the boxes, arrow-key selection, `enter` for details
- btop-style resource panels: the selected job's CPU, memory and GPU as braille graphs, and every node of its partition (CPU load, memory) with the job's node highlighted
- Resource sampling in the job driver: the job's process tree every 2 s (`CATENA_SAMPLE_SECONDS`), GPUs through `nvidia-smi`, into `<run>/_catena/metrics/<job>.jsonl`; the `started` event records the cores and memory the job got
- `RunJob.metrics()`, `RunJob.allocation()`, `Executor.nodes()`; API `GET /runs/{id}/jobs/{job}/metrics` and `GET /clusters/{name}/nodes`; TypeScript `metrics()` and `nodes()`
- `dev/slurm/example/demo.yml`: a five-job pipeline that runs for a couple of minutes, to try the monitor; the test cluster installs `catena[all]`

### Fixed
- `catena monitor` never refreshed from the cluster in v0.5.0: the run store was used from the refresh thread (SQLite refuses that); the store is now shared safely between threads
- A Python (or R, Julia…) script with `job_script_args` ran its command line under the script's own interpreter and failed with a syntax error; such scripts now travel inline and are run by their interpreter with the arguments, on the cluster and from a laptop alike
- Light theme: the header and footer bars use light text on their dark ground

## 0.5.0 – 2026-12-04

`catena serve`, the HTTP API, and `catena monitor`, the terminal monitor. Full change record: [v0.5.0 change record](https://c-demone.github.io/catena-py/changes/v0.5.0/).

### Added
- `catena serve`: HTTP API (FastAPI, OpenAPI at `/api/v1/openapi.json`, Swagger UI at `/api/v1/docs`) for clusters (profiles, check, partitions), manifests (validate, plan, YAML ⇄ graph JSON), runs (submit, list, detail with live DAG and timeline, cancel) and the monitor (job details, events, logs, Lux outputs and table previews)
- Live updates over server-sent events: job states, every run event, run summary, log text
- Desktop mode: `127.0.0.1` with a bearer token, written with the address to `~/.catena/serve.json` (mode 600) for local clients; `--cors` for browser apps
- Graph JSON (`catena.graph`, Apache-2.0): the editor's format, with dependency and data edges and node positions (kept under `ui:` in the YAML)
- `@c-demone/catena-client` in `clients/typescript`: types generated from the OpenAPI schema and a typed fetch/EventSource client; CI fails when it's out of date
- `catena monitor`: interactive terminal monitor (Textual) in the Catena Design System's colours and glyphs, dark and light: live job states and timeline, details and resource use, logs (stdout/stderr), events, cancel
- code-server sessions on the cluster: `catena session start|list|connect|stop` and `/api/v1/sessions` (a Slurm job, password in the OS keychain, direct URL on the cluster network or an ssh tunnel from your machine)
- Extras: `serve`, `monitor`, `all`
- Docs: *Guide → HTTP API*; `catena monitor` in *Guide → Job monitor* with screenshots

### Changed
- pydantic v2 (numbers in YAML are still accepted where strings are expected, as before)
- Unset sbatch defaults (`memory_per_node` and others) are `None` instead of `0`; they were never sent

## 0.4.0 – 2026-12-04

Run store and observability: the data behind the job monitor. Full change record: [v0.4.0 change record](https://c-demone.github.io/catena-py/changes/v0.4.0/).

### Added
- Run store: every run, job and event in SQLite (`~/.catena/catena.db`, or `$CATENA_HOME`); runs from v0.1–v0.3 (`~/.catena/runs/*.json`) are imported once
- Events: `run_submitted`, `job_submitted`, every `state_changed`, `details`, `run_finished`, plus the job driver's own events from inside each job (`started`, `modules_loaded`, `script_exited` with exit code and duration, `output_sealed` with rows and bytes, `finished`)
- Job details for every job (submit/start/end times, node, exit code, reason, partition, requested CPUs/memory/time, log paths), kept when the job finishes because slurmctld forgets finished jobs after `MinJobAge`
- Resource use from Slurm accounting (CPU time, peak memory) where the cluster has slurmdbd; job states fall back to accounting once slurmctld has forgotten a job
- `Executor` interface (`state`, `details`, `accounting`, `cancel`) with `SlurmExecutor` behind it
- Python API: `catena.runs.Run` (`load`, `refresh`, `wait`, `events`, `timeline`, `job`), `RunJob.details()`, `RunJob.logs()`, `RunJob.follow()`; `Manifest.run`
- CLI: `catena show RUN` (timeline, nodes, exit codes, CPU time, peak memory), `catena events RUN [--job] [--json]`, `catena logs RUN JOB [--err] [--follow]`; runs can be named by a unique prefix or `latest`
- Logs and driver events of remote runs over ssh: profile key `ssh_files` (default: `ssh_tunnel`)
- Test cluster: slurmdbd with MariaDB (`SLURM_ACCOUNTING=1`, the default); `run-example.sh` ends with `catena show`
- Docs: *Guide → Job monitor*

### Changed
- `catena status` and `catena runs` read the run store; `Jobs.poll()` reports state changes through `Jobs.on_change`, which `Manifest` uses to record them
- Every job of a manifest run goes through the job driver (to report its events)

## 0.3.0 – 2026-12-03

Remote and multi-cluster: run catena from a laptop or desktop against any number of clusters. Full change record: [v0.3.0 change record](https://c-demone.github.io/catena-py/changes/v0.3.0/).

### Added
- Credential providers per cluster profile (`auth:`): `scontrol` (on the cluster, renewed automatically, one token shared by all jobs) and `token` (a pre-issued JWT from `$CATENA_TOKEN_<PROFILE>`, the OS keychain or `$SLURM_JWT`), so catena runs from a laptop or desktop
- `catena login PROFILE` / `catena logout PROFILE`: keep a token in the macOS Keychain, Windows Credential Manager or Secret Service; `catena check` shows where the token came from and when it expires
- Profile keys `auth`, `user`, `token_lifespan`; job options `account`, `comment`, `current_directory`
- **Remote execution**: a profile with `work_dir` (a folder on the cluster) lets catena run on a laptop or desktop and submit to the cluster: jobs start in `work_dir`, logs go to `log_dir` (default `work_dir`), Lux data to `<work_dir>/lux`; jobs run in a login shell with the user's cluster environment; local `PATH`/`HOME` are not sent
- Connection settings per profile: `tls_verify` (`true`, `false` or a CA bundle) and `ssh_tunnel` (catena opens and closes `ssh -N -L` itself)
- `catena plan|run --cluster PROFILE` overrides the manifest's cluster profile
- `job_script: cluster:/path` runs a script that lives on the cluster in place (interpreter by extension, `command:` and `job_script_args` honoured)
- `catena check` shows where it connected; clearer errors for untrusted certificates, refused connections and failed tunnels
- Docs: *Guide → Clusters & credentials* and *Guide → Remote execution* (setup on the cluster and on your machine)
- Test cluster with Slurm 25.11 (Ubuntu 26.04, REST API v0.0.41–v0.0.44) next to 23.11; the profile uses the newest API served. CI runs the example on both, on the cluster and from outside, and tests Python 3.10, 3.12, 3.13 and 3.14

### Fixed
- `current_directory` in a manifest was silently dropped (the field was missing from the job options model), so jobs always started in the manifest's local folder
- A missing config file or cluster profile raises a clear error instead of exiting or failing later
- The JWT was printed by `str(SlurmJob)`; it now shows the auth method

### Changed
- `env_modules` are loaded by the job on the compute node instead of in the submitting process; a failed load fails the job with exit code 4
- Lux paths are built as POSIX paths, so catena on Windows sends valid cluster paths
- Test cluster: the `catena` home folder belongs to the user and `~/catena` is ready as a remote `work_dir`
- License: AGPL-3.0-only with a commercial option; the `lux` package, the job driver and the examples are Apache-2.0 so code that runs in jobs is never affected ([LICENSING.md](https://github.com/c-demone/catena-py/blob/main/LICENSING.md)). v0.1.0 and v0.2.0 stay available under MIT
- Python 3.10 or newer (3.9 is end of life)
- SPDX headers in every source file; `CONTRIBUTING.md` with the contributor license agreement

## 0.2.0 – 2026-12-02

Test cluster and slurmrestd compatibility. Full change record: [v0.2.0 change record](https://c-demone.github.io/catena-py/changes/v0.2.0/).

### Added
- `dev/slurm/`: one-container Slurm 23.11 test cluster (slurmrestd v0.0.40, JWT) for a laptop or small server, capped at 2 CPUs / 2 GB, with catena installed from the repo and a smoke test (`run-example.sh`)
- `catena check --cluster PROFILE`: token, controller ping and the REST API versions slurmrestd serves
- Memory with units (`512M`, `2G`) and Slurm time formats (`"01:30:00"`, `"1-00"`) in job options
- Jobs with only a `command:`
- Default job logs in `<lux_root>/<run-id>/_catena/logs/`
- Docs: *Development → Test cluster*; job option units and defaults; `catena check`
- CI/CD: `ci.yml` (tests, package build, example pipeline on the test cluster), `docs.yml` (strict build, publish from `main`), `release.yml` (a `v*` tag builds the sdist and wheel and creates the GitHub Release); README badges

### Fixed
- Request bodies for slurmrestd v0.0.39+ as a real v0.0.40 accepts them: top-level `script`, `current_working_directory`, `standard_output`/`standard_input`, `{set, number}` values for memory and time, flag lists, no `mail_type: NONE`
- Only the job options a manifest sets are sent (model defaults were rejected)
- Jobs failing at once when the working directory isn't writable
- Clear error instead of a JSON decode error when slurmrestd doesn't serve the profile's `api_version`
- `--log-level` after the subcommand; no "no module system" warning off-cluster
- Test cluster image: `slurm-wlm-jwt-plugin` (slurmctld needs it for JWT) and `file` (script type detection)
- Test cluster on cgroup v2 hosts (Docker Desktop on macOS/Windows, recent Linux, GitHub runners): controllers are delegated and `system.slice` created before slurmd starts; startup failures print the Slurm logs

### Changed
- Job stdout/stderr default to the run folder instead of the working directory

## 0.1.0 – 2026-11-29

First release of the rebuilt Python backend (pipelines, Lux hand-off, CLI). Full change record: [v0.1.0 change record](https://c-demone.github.io/catena-py/changes/v0.1.0/).

### Added
- DAG pipelines: `dependencies:` (all Slurm types) and Lux `inputs:` build a validated `TaskDAG`; jobs are submitted in topological order with real `--dependency` job ids
- Lux data hand-off between tasks in any language (`lux_root`, `inputs`, `outputs`), a job driver that seals outputs written without an SDK, and the `lux` Python package
- `catena` CLI built on rich: `plan`, `run [--wait]`, `status [--watch]`, `runs`, `lux inspect|seal`, `version`
- Run records in `~/.catena/runs/`; failed `afterok` parents cancel their children (`SKIPPED`)
- slurmrestd v0.0.39+ request bodies; `SlurmJob.state()`, `cancel()`, `payload()`
- Packaging (`catena` console script, `lux` extra), 69 unit tests, GitHub Actions CI
- Logo, icon and Electron loading screen in `static/`
- Development guide in the docs: setup, layout, testing with the fake cluster, building/publishing docs, releasing
- Docs restyled in the catena colours (light/dark), navigation tabs, home page hero and feature cards, Mermaid diagrams, copy buttons on code blocks

### Fixed
- Dependent jobs, manifest submission, monitoring and imports on current Python (setuptools, ruamel.yaml, `MODULESHOME`)
- Manifest option merging, module leakage between jobs, shell script shebangs and several smaller bugs

### Security
- Only an allowlist of environment variables is forwarded to jobs
- The Slurm JWT is no longer logged
- Private keys are written with mode 0600

### Changed
- `python -m catena <manifest>` is now `catena run <manifest>`; Python ≥ 3.9; default `api_version` 0.0.40
