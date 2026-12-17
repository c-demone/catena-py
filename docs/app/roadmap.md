# catena-app — Roadmap

> **Current status:** v0.1.0 released (bundles catena 0.7.1)
> **Next up:** v0.2.0 — Pipelines: projects in any folder, the visual pipeline editor, runs started from the app
> **Goal:** v1.0.0 — released with catena 1.0: a workspace for an organisation's own HPC, on Slurm and Kubernetes
> **Last updated:** 2026-12-17

catena-app is where people build pipelines, run them on their own clusters, see why a
run failed and make the next one better. Everything it shows comes from `catena serve`,
so each app version starts once the catena release it needs is tagged; the app never
waits on an unreleased backend feature. catena's own plan is on the
[catena roadmap](../roadmap.md).

---

## At a glance

| Version | What it adds | Needs catena | Status |
| --- | --- | --- | --- |
| **v0.1.0** | Installers with catena inside; connections and sign-in; Clusters page; runs list; live run monitor with logs, events, cancel, retry | 0.6.2 | ✅ Released |
| **v0.2.0** | **Pipelines:** projects in any folder (git optional); the visual pipeline editor; start and re-run runs from the app | 0.7.2 | Next |
| **v0.3.0** | **Code:** one workspace with code-server; the app's file browser; open a step's code from its box; Open Remote - SSH | 0.8 | Planned |
| **v0.4.0** | **Data:** a run's Lux outputs, sample previews, lineage and schema; compare two runs | 0.8 | Planned |
| **v0.5.0** | **Home and Insights:** what needs attention; requested vs used per job; apply recommendations | 0.9 | Planned |
| **v0.6.0** | **Assistant and Admin:** the catena assistant on every screen; model provider setup; Admin area and the web build for team servers | 0.9 | Planned |
| **v0.7.0** | **Kubernetes:** Kubernetes clusters, container images in the editor, pods in the monitor | 0.10 | Planned |
| **v1.0.0** | Released with catena 1.0; signed installers and auto-update | 1.0 | Goal |

---

## v0.1.0 — First release ✅

- [x] Electron + React + Vite; catena bundled and started by the app
- [x] Connections: this computer and team servers; OIDC sign-in (authorization code + PKCE) or a token
- [x] Clusters page: add, test step by step, sign in; the cluster and partition picker
- [x] Runs list and the live run monitor: graph, job details, logs, events; cancel, retry; reused jobs and arrays
- [x] Version sync: `package.json` pins the bundled catena and the server range; CI checks the client and the frozen builds

## v0.2.0 — Pipelines

Build a pipeline in the app and run it, without leaving it.

- [ ] **Projects in any folder.** A new project is a plain folder with a starter
      `catena.yml`; any existing folder opens too. Git isn't needed to start: when the
      folder isn't a repository, the app offers to make it one (with a `.gitignore` for
      Lux outputs and logs) and to push it to a new or existing GitHub repository
- [ ] **The visual pipeline editor** on `@c-demone/canvas`: open a manifest or start
      empty; drag task boxes from the palette, connect them, set each task's script (from
      the project, a GitHub repository and path, or the cluster), resources and inputs;
      the YAML side by side, kept in step both ways
- [ ] **Start runs from the app** on a chosen cluster and partition; re-run, retry and run
      one step from the editor and the monitor
- [ ] **Auto-bump:** each catena release opens a pull request here that moves the pin and
      the TypeScript client to it; this release bundles catena 0.7.2

## v0.3.0 — Code

One workspace, not two: code-server shows only its editor, tabs and terminal; the
explorer and the pipeline strip are the app's.

- [ ] code-server as the editor, on this computer by default or on the cluster
- [ ] The app's explorer: the project's files, the pipeline's steps and their states, Lux
      data and the cluster's files, with catena's file and folder icons
- [ ] Open a step's code from its box; *Run this step* and *Run from here* above its entry point
- [ ] *catena Dark* and *catena Light* themes and the *catena Icons* icon theme for code-server
- [ ] Open Remote - SSH to the cluster's login node, filled in from the Clusters page

## v0.4.0 — Data

- [ ] A run's Lux outputs: preview a sample, its schema, which job wrote it and which read it
- [ ] Compare two runs: states, durations, resource use, code and outputs side by side

## v0.5.0 — Home and Insights

- [ ] Home: failed runs, recommendations waiting, cluster queues, recent work
- [ ] Insights per pipeline and job: requested vs used CPU, memory and time, queue wait,
      core-hours; apply a recommendation to the next run, turn on automatic tuning, or write
      it into the manifest as a diff or a pull request

## v0.6.0 — Assistant and Admin

- [ ] The catena assistant, opened from an **Ask** button on every screen and aware of
      what it shows. Read-only; it links the runs, logs and queries its answers come from.
      Built on `catena mcp`, as the signed-in user
- [ ] Model provider setup the first time Ask opens: Claude (with your own key), a local
      model, or another provider (GPT, Gemini, Azure OpenAI, any OpenAI-compatible
      endpoint). On a team server, the providers an admin allows
- [ ] A local model as a one-click download (not in the installer), run on this computer
- [ ] Admin (team servers): users and roles, audit log, secrets, allowed model providers,
      optimization limits
- [ ] The web build, served by a team server

## v0.7.0 — Kubernetes

- [ ] Kubernetes clusters on the Clusters page: a kubeconfig context and namespace, queues and quota
- [ ] Each step's container image in the editor
- [ ] Pods and their events in the run monitor

## v1.0.0 — Stable

- [ ] Released with catena 1.0
- [ ] Signed installers (macOS notarisation, Windows signing) and auto-update
- [ ] Every hands-on check for the app done

---

## After 1.0

- **v1.1, with catena 1.1:** quantum services on the Clusters page; a step that runs on a QPU in
  the editor; the provider's job, shots and cost in the monitor
- The assistant proposes changes for you to approve: a retry with more memory, a code fix
- An authoring assistant that adds steps to the canvas and writes their scripts
- Questions about Lux data in plain language, answered with a query and a chart
- Schedules and data-arrival triggers

## Decided

- A project is any folder; git is optional, and the app helps turn a folder into a repository.
- On a team server, admins add clusters and users override their own fields.
- The assistant has no product name; it ships in the community edition with your own key.
- No single AI vendor: the model is a setting, and a local model is a download away.
- Each catena-app release bundles one catena release and works with a range of servers
  (see [Versions](index.md#versions)).
