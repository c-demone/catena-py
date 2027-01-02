# catena — Roadmap

> **Current status:** v0.8.0 released: Lux backends, code snapshots, team servers with several replicas, the audit log, `catena mcp`
> **Next up:** v0.9.0 — Insights; the hands-on checklist runs alongside and gates v1.0
> **Goal:** v1.0.0 — a stable backend on Slurm and Kubernetes that catena-app and other tools build on
> **Last updated:** 2027-01-02 (quantum circuit steps in v1.1, hybrid loops in v1.2)

catena-py is the backend: everything the UI shows comes from here. A rule that runs
through every release below: **all state, events, logs, metrics and data about a run
must be reachable through catena-py** (Python API, CLI and later the HTTP API), so the
UI can offer a full job monitor in the spirit of the Spark web UI.

The UI (`catena-app`) and Lux (Rust) are separate projects with their own roadmaps.

---

## At a glance

| Version | What we accomplish | Status |
| --- | --- | --- |
| **v0.1.0** | DAG pipelines on Slurm, Lux hand-off (Python reference), rich CLI, 69 tests, docs and development guide | ✅ Released |
| **v0.2.0** | Docker test cluster (2 CPUs / 2 GB), real slurmrestd run, request fixes, `catena check`, CI/CD and release workflow | ✅ Released |
| **v0.3.0** | Remote and multi-cluster: credential providers, modules on the compute node, scripts local or on the cluster | ✅ Released |
| **v0.4.0** | Run store and observability: event history, job details, accounting, logs, in-job events | ✅ Released |
| **v0.5.0** | `catena serve`: HTTP API with everything the job monitor needs, live updates; `catena monitor` terminal UI | ✅ Released |
| **v0.5.1** | Monitor graph view (DAG boxes, spinners) and btop-style resource graphs; fixes | ✅ Released |
| **v0.5.2** | Patch: `catena serve` cleans up its discovery file; *Try it on your laptop*; Lux Local and Lux Fabric | ✅ Released |
| **v0.6.0** | Enterprise server: multi-user plug-in points in catena (identity, run owners, pluggable store); `catena-enterprise` (commercial): OIDC sign-in, users and roles, credential vault, Postgres, container image | ✅ Released |
| **v0.6.1** | Check a user's Slurm account before impersonating; docs: how the pieces fit together, enterprise edition | ✅ Released |
| **v0.6.2** | For catena-app: cluster API and connection test, `auth: oidc`, the frozen sidecar; catena-app docs | ✅ Released |
| **v0.6.x** | Hands-on validation of v0.2–v0.6, demos, docs pass; fixes as patches | ⏭ Next |
| **v0.7.0** | Day-to-day operations: cancel a run, retry from the failed step, run one node (or a sub-graph) with stored upstream outputs, timeouts and retries | ✅ Released |
| **v0.7.1** | Local executor, Slurm job arrays, Apptainer containers, webhook notifications | ✅ Released |
| **v0.7.2** | Patch: the runs list checks running runs with their cluster; every cluster setting in `GET /clusters`; TypeScript client fixes | ✅ Released |
| **v0.8.0** | Lux backends (Lux Local built in; Lux Fabric chosen per profile, refused until the Rust Lux is ready), code snapshots, samples of remote outputs; team servers: cluster profiles in the store, several replicas, the audit log, per-user ssh keys; `catena mcp` | ✅ Released |
| **v0.9.0** | Insights: requested vs used per job, recommendations, and automatic tuning of resource requests | Planned |
| **v0.10.0** | Kubernetes executor: the same manifest runs on Slurm or Kubernetes | Planned |
| **v0.11.0** | Release candidate: real-cluster runs on Slurm and Kubernetes, security review, docs finalized, PyPI | Planned |
| **v1.0.0** | Stable: API v1 frozen, on PyPI, docs deployed | Goal |
| **v1.1.0** | Quantum: cloud QPUs as clusters (IBM Quantum, IonQ, D-Wave Leap, Amazon Braket, Azure Quantum); OpenQASM circuit steps with vendor plug-ins; steps on different clusters in one pipeline | Planned, pulled forward if ahead |
| **v1.2.0** | Hybrid loops: a bounded loop over steps, so a classical step can tune a circuit and run it again (variational workflows) | Planned |

The apps are separate projects that build on `catena serve` and can start as soon as
v0.5.0 is out, without waiting for 1.0: the **catena VS Code extension** and
**catena-app**. Each catena-app version starts once the catena release it needs is
tagged: Insights (app 0.5) and the assistant (app 0.6) need v0.9; Kubernetes in the app
(0.7) needs v0.10.

---

## v0.1.0 — Pipelines and data hand-off ✅

- [x] DAGs from `dependencies:` (all Slurm types) and Lux `inputs:`; validation of
      unknown jobs, missing outputs, cycles
- [x] Submission in topological order with `--dependency` built from real job ids
- [x] Lux v1 on-disk format, Python reference package, job driver that seals outputs
- [x] CLI: `plan`, `run --wait`, `status --watch`, `runs`, `lux`, `version`
- [x] Run records in `~/.catena/runs/`; children of failed parents reported `SKIPPED`
- [x] slurmrestd v0.0.39+ request bodies
- [x] Security: allowlisted environment, no JWT in logs, private keys `0600`
- [x] 69 unit tests with a fake slurmrestd; CI on Python 3.9 / 3.11 / 3.12
- [x] Docs restyle, development guide, change record
- [x] Relabel the branch and version as `0.1.0`, merge, tag, deploy docs

## v0.2.0 — Test cluster and slurmrestd compatibility ✅

- [x] `dev/slurm/`: one-container Slurm 23.11 cluster (slurmctld, slurmd, slurmrestd
      with JWT), capped at 2 CPUs / 2 GB, the repo mounted under `/data`, catena
      installed with a `dev` profile, `run-example.sh` smoke test
- [x] Run the example pipeline against a real slurmrestd (v0.0.40)
- [x] Fix request fields it rejects (top-level `script`, renamed fields,
      `{set, number}` memory/time, flag lists, only manifest-set options, log paths)
- [x] `catena check`: controller ping and served API versions
- [x] Docs: *Development → Test cluster*
- [x] CI job that starts the test cluster and runs the example; release workflow and README badges
- [x] Test against slurmrestd v0.0.41+ (done in v0.3.0: Slurm 25.11, API v0.0.44)

## v0.3.0 — Remote and multi-cluster ✅

- [x] Pluggable credential providers per cluster profile: `scontrol`
      (on-cluster) and `token` (pre-issued, kept in the OS keychain;
      `catena login` / `logout`)
- [ ] `oidc` provider (sign-in inside the app; slurmrestd trusts the provider):
      moved to v0.6.0, where the web app needs it; SSH only as an optional plugin
- [x] Python 3.10 minimum; AGPL-3.0 + commercial license, Apache-2.0 for job-side code
- [x] Environment modules loaded by the job driver on the compute node
- [x] `job_script` local (sent inline) or on the cluster (`cluster:/path`, run in place)
- [x] Direct HTTPS to slurmrestd by default (`tls_verify` with a site CA); optional SSH tunnel per profile
- [x] Remote profiles (`work_dir`): working directory, logs and Lux data on the cluster; login-shell job environment
- [x] `catena run --cluster <profile>`; later a per-job `cluster:`
- [x] Tested from outside the cluster against the Docker test cluster (direct and through an ssh tunnel)
- [x] Test cluster: Slurm 25.11 (API v0.0.41–v0.0.44) alongside 23.11, both in CI

## v0.4.0 — Run store and observability ✅

The data model behind the job monitor. Nothing is kept only in memory or only on the
cluster.

- [x] `Executor` interface (state, details, accounting, cancel) with Slurm behind it; submission stays in `SlurmJob` until the Kubernetes executor needs it moved
- [x] SQLite run store, event based: run submitted, job submitted, every state change
      with a timestamp, run finished
- [x] Job details from slurmrestd for every job: submit/start/end times, nodes,
      exit code, reason, partition, resources requested
- [x] Resource use from Slurm accounting (CPU time, peak memory) where slurmdbd exists;
      test cluster runs slurmdbd
- [x] Job driver events, written to `<lux_root>/<run>/_catena/events/<job>.jsonl`: started,
      modules loaded, script exit code, each output sealed (rows, bytes)
- [x] Logs readable from anywhere: read where Slurm writes them, locally or over ssh
      (`ssh_files`) for remote runs; no copies (slurmrestd can't serve files, so a copy
      wouldn't be more reachable)
- [x] Python API: `Run.events()`, `Job.details()`, `Job.logs()`, `Run.timeline()`
- [x] CLI: `catena events RUN`, `catena logs RUN JOB [--follow]`,
      `catena show RUN` (timeline and resource summary)
- [x] Migrate existing `~/.catena/runs/*.json` records into the store

## v0.5.0 — `catena serve` (HTTP API) ✅

- [x] Move to pydantic v2
- [x] FastAPI app; OpenAPI schema; generated TypeScript client for the UI
      (`clients/typescript`, kept in sync by CI)
- [x] Manifests: validate, plan, convert YAML ⇄ the UI's graph JSON (round trip)
- [x] Runs: submit, list, detail, cancel
- [x] Monitor endpoints: DAG with live states, timeline (Gantt data), job detail,
      events, logs (with follow), resource metrics, Lux outputs with schema and row
      preview, cluster and partition info
- [x] Live updates over server-sent events (state changes, log lines, events)
- [x] Desktop mode: local only, token in `~/.catena/serve.json`, SQLite, credentials
      in the OS keychain
- [x] `catena monitor`: interactive terminal monitor (Textual) in the design-system
      colours: live job states and timeline, job details and resource use, logs, events
- [x] Code-server sessions on the cluster: start, stop and connect (direct on the
      cluster network, or an ssh tunnel); an in-browser proxy through `catena serve`
      moves to catena-app
- [x] Tests against the fake cluster; API reference in the docs

## v0.5.1 — Monitor graph view and resource use ✅

- [x] `catena monitor` graph view: the DAG as boxes with state colours and a spinner on
      running jobs; arrow-key selection
- [x] btop-style CPU / memory / GPU graphs of the selected job, sampled by the job
      driver; node load of its partition from slurmrestd
- [x] Metrics and node endpoints in the API and the TypeScript client

## v0.5.2 — Patch ✅

- [x] `catena serve` removes `~/.catena/serve.json` when it stops (unless another server rewrote it)
- [x] Development setup installs every extra; the monitor page explains remote job graphs need `ssh_files`
- [x] *Try it on your laptop*: the Docker test cluster documented for users
- [x] Decided: catena runs without the Lux data fabric (Lux Local built in, Lux Fabric optional)

## v0.6.0 — Enterprise server (commercial edition)

The multi-user `catena serve` that the hosted web app runs on. The web UI itself is
catena-app's, served in the browser. The open-source server has the plug-in points; the
enterprise features are a separate commercial package, `catena-enterprise` (private
repository), that `catena serve` loads.

In catena (open source):

- [x] `catena.identity`: signed-in principals, `Authenticator` and `CredentialVault` plug-in points
- [x] Cluster profiles choose `identity: shared | impersonate | per_user`; `{user}` in `work_dir`
- [x] Runs and sessions have an owner; users see theirs, admins all
- [x] Run store in portable SQL, picked by URL (`CATENA_STORE`); plug-in stores by scheme
- [x] `catena serve` loads `catena.plugins`; `/auth`, `/me`, `/me/credentials`; a multi-user
      server runs only remote profiles and keeps clients off its filesystem

In catena-enterprise:

- [x] OIDC sign-in, tested end to end with Keycloak; Entra ID guide
- [x] Users and roles (`catena-admin`, an optional allowed role), admin routes
- [x] Per-user Slurm tokens in a Fernet-encrypted vault, key rotation
- [x] Postgres run store
- [x] Container image, compose with Postgres and Keycloak, deployment guide

## v0.6.2 — For catena-app ✅

- [x] Cluster profiles managed over the API; the step-by-step connection test
- [x] `auth: oidc` for clusters that trust the organisation's sign-in
- [x] `catena serve --port 0 --ready-json`; a frozen catena per OS on every release
- [x] catena-app's documentation lives on this site; diagrams in the design system's style

## v0.6.x — Validation, demos, docs

- [x] Check that a user's Slurm account exists before impersonating (Slurm runs an
      unknown user's job as `nobody`): v0.6.1
- [ ] Audit log export; per-user ssh file access for remote logs
- [ ] **Hands-on validation** of v0.2–v0.6 on the test cluster and a real cluster: CLI and
      terminal output, `catena monitor`, `catena serve`, and a full read of the docs site.
      Findings ship as v0.6.x patches before v0.7. Moved here from the 0.5.x patch series
      so feature work isn't held up; the running checklist grows with each release.
- [ ] **Demos**: `demo.yml` plus two showcase pipelines (an AI pipeline across Python, R
      and bash with Lux hand-off; a parameter sweep), each with a recorded terminal demo
      (asciinema cast and a GIF for the docs and README) of `catena run`, `catena monitor`
      and `catena serve`
- [ ] **Docs pass**: fix what the validation finds and fill missing concepts; the docs are
      finalized in v0.11.0

## v0.7.0 — Operations ✅

- [x] Cancel a whole run (`catena cancel`, `POST /runs/{id}/cancel`)
- [x] Retry a run from its failed step, reusing completed outputs in place
      (`catena retry`, `POST /runs/{id}/retry`; jobs shown as `REUSED`)
- [x] Run one node (or a sub-graph) with its upstream outputs taken from an earlier run:
      the inner loop when developing a DAG node (`--only`, `--downstream`, `--from-run`)
- [x] Per-job timeouts and automatic retries inside the Slurm job (`retries`,
      `retry_delay`, `timeout`)

## v0.7.1 — Operations, continued ✅

- [x] Local executor (`--cluster local`): the whole pipeline or one node on your own
      machine, with the same driver, run store and monitor; inputs from an earlier run
      that this machine can read (a sample of a cluster run's outputs comes with v0.8)
- [x] Slurm job arrays (`array`, `array_parallel`; counts, ranges and parameter sweeps),
      shown as one node with per-task states; each task writes its part of an output
- [x] Container jobs: `container` runs the script through Apptainer (or Singularity)
- [x] Notifications on run end (webhooks, sent once; `catena serve` watches runs that have them)

## v0.7.2 — Fixes from building catena-app ✅

- [x] catena-enterprise's Postgres store starts again: the job-array column `array` is a
      reserved word in Postgres, now quoted
- [x] `GET /runs` checks runs still marked running with their cluster, so a finished run
      doesn't stay *running* in lists (`?refresh=false` skips it); `remote` as a boolean
- [x] `GET /clusters` returns every setting as written, so an editor that saves a profile
      back with `PUT` (which replaces it) loses nothing
- [x] TypeScript client: `RunSummary` as each endpoint sends it (`job_count` and
      `completed` in lists, `counts` per run); `followLogs` passes on the server's warnings

## v0.8.0 — Lux backends ✅

catena runs without the Lux data fabric. Two tiers share one contract (manifest
`inputs`/`outputs`, the `LUX_*` variables, the Lux v1 on-disk format), so a pipeline moves
between them unchanged:

- **Lux Local** (built in, the default): a folder on the cluster's shared filesystem,
  Arrow/Parquet files, the job driver seals outputs. No daemon, nothing to install on the
  cluster. Covers a single site completely.
- **Lux Fabric** (the Rust Lux, optional): multi-site and cloud bursting, the HSM-like mount,
  caching, and later Lux's compute engine (built on Sail: Spark Connect, SQL and DataFrames on the fabric).

- [x] A Lux backend interface in catena (`lux_backend: local | fabric` per cluster profile);
      `fabric` is refused with a clear message until the Rust Lux ships `luxdf`
- [x] Lux Local stays in catena (Apache-2.0), built in
- [x] Code snapshots: the project's files are snapshotted per run (content-addressed, in
      `<lux_root>/_code/<hash>/`, size limit configurable), and remote runs carry them to
      the cluster and start in the run's own copy, so code no longer has to be there first;
      each run records the code it ran ([Code snapshots](snapshots.md))
- [x] A sample of a remote run's table output, copied over ssh for previews
- [x] Manifests sent as text are checked in a private temporary folder; `--partition` for a run
- [x] Team servers: cluster profiles in the run store, every replica sees the same ones,
      users set their own `work_dir`/`ssh_files`; one webhook watcher across replicas; run and
      log streams resume on another replica
- [x] Audit log: who did what, `GET /audit`, `catena audit`, JSON lines for a SIEM ([Audit log](audit.md))
- [x] Per-user ssh keys for reading logs on a team server, so the cluster's permissions apply
- [x] `catena mcp`: catena's API as read-only MCP tools (runs, events, logs, jobs, outputs,
      clusters, manifests), acting as the signed-in user with their roles
      ([AI assistants](mcp.md)). Changing tools (submit, retry, cancel) follow as separate
      tools the client confirms; catena-app's assistant is built on the same tools
- [ ] Moved to v0.9: Lux Fabric backend (`luxdf seal`), conformance tests shared with the Lux
      repository, and fetching a sample of a remote run's outputs as inputs for the local
      executor

## v0.9.0 — Insights

Every run already records what each job asked for and what it used (Slurm accounting,
since v0.4). v0.9 turns that into recommendations, and can apply them.

- [x] Insights API: `GET /pipelines/{p}/insights` and `catena insights`. Per job over its
      recent runs: CPUs, memory and time requested vs used, queue wait, core-hours, how it
      ended. A job is recognised across runs by pipeline and job name, plus the code hash
      and an input-size bucket from v0.8
- [x] Recommendations: memory, time limit, CPUs, partition, array parallelism, and skipping
      work whose code and inputs haven't changed. The thresholds are settings
- [x] `optimize: off | suggest | auto` per pipeline (suggest is the default). `auto` applies
      resource recommendations (memory, time, CPUs) at submit, within limits an admin sets
      and never below the highest peak seen; a failure after a change restores the old value
      and pauses `auto` for that job. Each change is a `tuned` event on the run, kept in the
      run store (the manifest stays the source of truth) and reversible
- [x] Insights tools in `catena mcp`
- [x] A local run reads a sample of a remote run's outputs (`--sample`), moved from v0.8
- [x] catena's own CI runs against Postgres too (catena-enterprise's store), so a store
      change can't break team servers again
- [x] Schema migrations (`catena migrate`, `CATENA_MIGRATE`), so a team server's replicas
      roll to a new version on one database; an `org_id` on every table that holds a
      team's data, so a hosted catena (2.0) extends the schema rather than rewriting it

## v0.10.0 — Kubernetes executor

A third executor beside Slurm and local; the cluster a run goes to picks it, and the
manifest doesn't change. The local executor already does what Kubernetes needs from
catena: start each job when its parents finish, retry it, measure what it used.

- [ ] A job is a Kubernetes Job (one pod) in the user's namespace; job arrays become
      Indexed Jobs
- [ ] `container:` is the job's image (the same key as Apptainer on Slurm); CPUs, memory,
      GPUs and time as requests, limits and `activeDeadlineSeconds`
- [ ] Queues and quotas through Kueue
- [ ] Lux data through a shared volume, or object storage through Lux Fabric
- [ ] Logs from the pod, usage from the job driver's measurements, so insights work the same
- [ ] Runs as the user's namespace and service account; Kubernetes trusts the same OIDC sign-in
- [ ] Cluster profiles for Kubernetes (a kubeconfig context and namespace), covered by the
      cluster API and the connection test
- [ ] A k3s test cluster with Kueue under `dev/`, beside the Slurm one; CI runs the example on it
- [ ] Tested on AKS as the managed service

## v0.11.0 — Release candidate

- [ ] Both reference pipelines on a real Slurm cluster and on Kubernetes: a public-data AI pipeline (Python, R or Julia, train, evaluate) and an HPC parameter sweep (job array, aggregate, report)
- [ ] Review of credential handling, secrets and the environment allowlist
- [ ] Docs complete: API, providers, deployment, monitoring
- [ ] Packaging and publishing to PyPI
- [ ] **Every hands-on check done**: the running validation checklist (each release adds
      its checks; catena, catena-enterprise and catena-app) is ticked through, and what it
      found is fixed. Nothing ships as 1.0 that has only been tested by machines

## v1.0.0 — Stable

- [ ] API v1 frozen
- [ ] Published on PyPI and tagged
- [ ] Docs deployed from `main`

---

## Apps (separate repositories, on the v0.5.0 API)

Every client talks to the same backend: the CLI and `catena monitor` use the library or
`catena serve`; the VS Code extension and catena-app talk to `catena serve`. catena-app
starts its own local `catena serve`, the way Rubix starts `rubixd`; the enterprise web app
is the same server hosted for many users (v0.6.0).

- **catena VS Code extension**: DAG view of a manifest, each node linked to its script,
  run node / run DAG, the run monitor, logs, a Lux browser. Works in code-server and in
  desktop VS Code. Can start right after v0.5.0.
- **catena-app** (desktop and web): the visual DAG editor on the shared Rubix canvas
  package, the job monitor, a Lux file explorer, and **code-server built in**: write any
  language with VS Code extensions (from Open VSX) next to the DAG; clicking a node opens
  its code. Code-server runs on your machine by default; catena and Lux handle job
  submission and moving code and data to the cluster. Starts when the canvas package is
  ready.

## v1.1.0 — Quantum

Quantum services join Slurm, local and Kubernetes as places a step can run, so a pipeline
can prepare data on Slurm, run a step on a QPU and analyse the results on Slurm again.

- [ ] Steps on different clusters in one pipeline: a job names its own `cluster:`; catena
      submits a job when its parents on other clusters finish, and Lux carries the data
- [ ] A quantum executor: a cluster profile can be a quantum service and device. catena
      runs the step's script (built with the provider's SDK), follows the provider's job,
      cancels it, and seals the results into Lux; shots, QPU time and cost are its usage
- [ ] Providers: IBM Quantum (Qiskit Runtime), D-Wave Leap, Amazon Braket and Azure
      Quantum; Google Quantum AI for users with approved access
- [ ] Credentials through the existing providers (keychain, or the team server's vault)
- [ ] Tested on each SDK's local simulator; an example pipeline from Slurm to a QPU and back
- [ ] **Circuit steps**: a step can be an OpenQASM circuit instead of a script, run on
      any quantum backend through a small plug-in, so pipelines stay vendor-neutral
      (below). Scripts built with a provider's SDK stay for what a circuit can't say:
      Qiskit Runtime primitives and sessions, and annealers such as D-Wave

### Circuit steps (OpenQASM)

**Goal.** Write the circuit once, in OpenQASM, and choose where it runs by cluster
profile: IBM, IonQ, Braket, Azure or a local simulator. catena submits it, waits in the
vendor's queue, and seals the measurement counts into Lux, so the next step reads them
like any other output.

```yaml
jobs:
  - prepare:
      job_script: prepare.py
      outputs:
        theta: {kind: table}            # circuit parameters
  - ansatz:
      cluster: ibm-heron                # a quantum profile, below
      quantum:
        circuit: circuits/ansatz.qasm   # OpenQASM 3 (2.0 accepted)
        shots: 4000
        parameters: prepare.theta       # binds the circuit's `input` angles
        max_queue: 6h                   # give up if the vendor hasn't started it
        max_cost: 25                    # in the profile's currency; refused above it
      outputs:
        counts: {kind: table}
  - analyse:
      job_script: analyse.py
      inputs:
        counts: ansatz.counts
```

```yaml
clusters:
  ibm-heron:
    executor: quantum
    backend: ibm              # the plug-in
    device: ibm_torino
    credentials: keychain     # or the team server's vault
  sim:
    executor: quantum
    backend: local            # free, runs on your machine; CI uses it
```

**Backend plug-in interface.** A backend is a small Python package found through an
entry point (`catena.quantum`), the way `catena serve` loads plug-ins today. Roughly:

```python
class QuantumBackend(Protocol):
    def devices(self) -> list[Device]             # qubits, gate set, QASM version, max shots
    def estimate(self, job: CircuitJob) -> Estimate    # cost, and queue length if the vendor says
    def submit(self, job: CircuitJob) -> str      # the vendor's job id
    def status(self, job_id: str) -> QuantumState  # queued (position), running, done, failed
    def result(self, job_id: str) -> Counts       # {bitstring: count} plus metadata
    def cancel(self, job_id: str) -> None
```

catena does the rest the same for every vendor: the run store, events, retries,
`catena cancel`, the monitor (queue position, shots, QPU time, cost as the step's usage)
and insights. The circuit file is part of the run's code snapshot, so each run records
the circuit it ran. First plug-ins: `local` (a simulator), `ibm`, `ionq`; Braket and
Azure follow, since both reach several vendors' hardware.

**Data hand-off.** `counts` is a Lux table with `bitstring` and `count` columns; the
seal's metadata carries the backend, device, vendor job id, shots, the parameters'
hash and the cost. The next step reads it through `LUX_*` like any other table, in any
language.

**Open questions**

- Credentials per vendor: an IBM token, an IonQ key, AWS and Azure sign-ins. Which fit
  the existing providers (keychain, vault) as they are, and which need a new kind
- Queue timeouts: the vendor's queue can take hours. Is `max_queue` separate from the
  step's `timeout` (run time), and does a step that times out in the queue retry, move
  to another device, or fail
- Cost limits: per step, per run and per user on a team server; what to do when a
  vendor gives no price up front; whether the local simulator runs first as a dry run
- Licence of plug-ins under the Community split: the interface Apache-2.0 like
  `catena.identity`, so anyone can write a backend, closed or open; whether the
  bundled plug-ins are Apache-2.0 or AGPL with catena's core
- Transpiling: send OpenQASM as written and let the vendor transpile, or transpile in
  the plug-in so the run records the exact circuit that ran on the device

## v1.2.0 — Hybrid loops

Variational algorithms (VQE, QAOA) run a circuit, let a classical optimiser pick new
parameters, and run it again until it converges. v1.2 adds a bounded loop over steps so
that fits in one pipeline. Loops help classical work too: convergence runs and
parameter searches.

```yaml
jobs:
  - vqe:
      loop:
        body: [ansatz, optimise]
        start: {theta: prepare.theta}    # the first pass's input
        carry: {theta: optimise.theta}   # each later pass's input
        until: optimise.done             # a value the classical step writes
        max_iterations: 40
        max_cost: 200                    # across every pass
```

- [ ] A loop unrolls into passes in the run store (`ansatz#1`, `optimise#1`, …), so each
      run is still a DAG and retry, reuse and the monitor work pass by pass
- [ ] Every pass's outputs are kept and readable (`ansatz.counts#3`); the monitor shows
      the passes and a chart of the value `until` watches
- [ ] Loops end on `until`, `max_iterations` or a cost limit, and say which
- [ ] An example: VQE for a small molecule, Slurm or local optimiser, simulator and QPU
- Open: the exact syntax, and whether a pass can run on a different device than the last

## After 1.0

- **Skip unchanged work automatically** (`optimize: auto` for reuse; suggest-only until then)
- **Kubernetes, further**: a startup container that injects the static job driver, code and
  data through `lux-csi`, optional `build:` for images
- **Schedules and data-arrival triggers** in `catena serve`
- **Rubix link**: deploy a cluster and open it in catena

## Decided

- Credentials come from pluggable providers; the default path is self-contained in the
  app, not SSH to a login node.
- Environment modules load on the compute node.
- Job scripts can live locally or on the cluster.
- catena runs as a desktop app and as a web app from the same `catena serve` core.
- Licensing: open source under `AGPL-3.0-only` with a commercial license; manifest and event schemas and API clients under `Apache-2.0`.
- Editions: Community (CLI, library, desktop app, every executor, full monitor) and Enterprise (the hosted web app, SSO/SCIM, roles, audit, HA, multi-tenant, policy controls, LTS, support).
- FastAPI, server-sent events, SQLite (local) and Postgres (enterprise), pydantic v2 from v0.5.0.
- Cluster profiles: admin-managed system config, overridable per user.
- The shared UI package with Rubix is themeable; each app keeps its own look.
- catena runs without the Lux data fabric: Lux Local is built in and covers a single site;
  Lux Fabric (the Rust Lux) is an optional backend. 1.0 doesn't wait for Lux core.
- `catena serve` is the one backend; the CLI, `catena monitor`, the VS Code extension and
  catena-app are clients of it.
- catena-app embeds code-server (Open VSX extensions), running locally by default; a
  code-server session on the cluster is optional. Microsoft's Remote-SSH isn't available
  in code-server; the open-source alternative is an escape hatch, not the main workflow.
- Every piece of run data is available through catena-py, so the UI can be a full
  job monitor.
- Both Slurm and Kubernetes ship in 1.0 (Kubernetes in v0.10), tested on k3s and AKS.
- Tuned values live in the run store, applied on top of the manifest; writing them into
  the manifest is a user action (a diff or a pull request).
- Schedules and data-arrival triggers come after 1.0; until then, cron or Airflow.
- Agents reach catena through `catena mcp`, as the signed-in user. The model is a setting
  (Claude, GPT, Gemini, Azure OpenAI, any OpenAI-compatible endpoint); the community
  edition brings its own key, the enterprise edition lets an admin choose the providers.
