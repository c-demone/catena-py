# catena-app design
---

The app is a client of `catena serve`, like the CLI's server mode and the VS Code
extension: it never talks to Slurm or reads catena's database. Everything below rests on
the HTTP API, which is why the app works the same against a server on your laptop and a
team's enterprise server ([How it fits together](../architecture.md)).

## Inside the desktop app

![Inside the desktop app, main starts and guards everything the page uses](../images/diagrams/app-light.svg#only-light)
![Inside the desktop app, main starts and guards everything the page uses](../images/diagrams/app-dark.svg#only-dark)

The same stack as Rubix: Electron, React, TypeScript, Vite, Zustand, and the shared
canvas package [`@c-demone/canvas`](https://github.com/c-demone/canvas) for the
pipeline graph.

| Part | Does |
| --- | --- |
| **main** | starts and stops the bundled `catena serve` (`--port 0 --ready-json`) and code-server; runs sign-in through the system browser; keeps tokens in the OS keychain |
| **preload** | a small typed bridge: connections, sign-in, sidecar status. Context isolation on, no Node in the page |
| **renderer** | the screens; talks to `catena serve` with catena's [TypeScript client](https://github.com/c-demone/catena-py/tree/main/clients/typescript) |

## Connections and sign-in

The app asks each server how to sign in (`GET /api/v1/auth`) and adapts.

| Connection | How it starts | Sign-in |
| --- | --- | --- |
| This computer (default) | the bundled catena, started by the app | a token the app makes; nothing to do |
| A team server | its URL | its token, or the organisation's sign-in (authorization code with PKCE, in the system browser) |

Every job runs as a real Slurm account:

![Every sign-in ends at a real Slurm account](../images/diagrams/identity-light.svg#only-light)
![Every sign-in ends at a real Slurm account](../images/diagrams/identity-dark.svg#only-dark)

See [`auth: oidc`](../clusters.md#auth-oidc-your-organisations-sign-in) and
[Multi-user servers](../clusters.md#multi-user-servers-identity).

## Screens

| Screen | What it shows |
| --- | --- |
| Clusters | every cluster with its state (reachable, signed in, token expires in 6 h); add one, test it step by step, sign in, remove |
| Runs | newest first: state summary (`3 ✓ · 1 ◐ · 1 ○`), run id, manifest, cluster, owner on team servers, submitted, duration |
| Run monitor | the graph with each job's state ring and glyph, the run's summary line and **Cancel**; the selected job's details on the right; its logs and events in the dock |
| Project editor (0.2) | task palette and files; task boxes to drag and connect; the task's source (GitHub, the project, the cluster), script, interpreter, resources; **Run on** picks cluster and partition |
| Code (0.3) | code-server in a tab, the app's own file browser, a terminal on the cluster through Open Remote - SSH |

The look follows the Catena Design System: the state colours and glyphs of the job
monitor, cyan only for what's moving, Inter and JetBrains Mono, no shadows.

## Live data

Live states come from `GET /runs/{id}/stream` (server-sent events). Each `state` event
updates one job on the canvas without moving anything; the browser reconnects by
itself and `Last-Event-ID` means no event is lost. Logs stream from
`/runs/{id}/jobs/{job}/logs/stream`.

## What catena provides for it

| App needs | catena |
| --- | --- |
| runs, live states, logs, events, cancel | 0.5 |
| sign-in, who am I, team servers | 0.6 |
| the bundled catena, the cluster API, `auth: oidc` | 0.6.2 |
| projects, tasks from GitHub, the file browser, local code-server | 0.7.0 (planned) |
