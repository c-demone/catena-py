# How catena fits together
---

catena is one backend with several clients. **`catena serve` is the only piece that
talks to Slurm**; the command line, the terminal monitor, the desktop and web app and the
VS Code extension all talk to it, or use the same Python library it's built on.

![Every client goes through catena serve; only it talks to Slurm](images/diagrams/system-light.svg#only-light)
![Every client goes through catena serve; only it talks to Slurm](images/diagrams/system-dark.svg#only-dark)

## The pieces

| Piece | Where | Licence | What it is |
| --- | --- | --- | --- |
| **catena** | [catena-py](https://github.com/c-demone/catena-py) (this site) | AGPL-3.0-only, or commercial | the Python library, the CLI, `catena monitor`, `catena serve`, Lux Local |
| **TypeScript client** | `clients/typescript` in catena-py | Apache-2.0 | a typed client for the HTTP API, used by the apps |
| **catena-enterprise** | private repository | commercial | a plug-in for `catena serve`: single sign-on, users and roles, an encrypted credential vault, Postgres ([Enterprise edition](enterprise.md)) |
| **catena-app** | [catena-app](https://github.com/c-demone/catena-app) (in development; [docs](app/index.md)) | desktop: Community; hosted for a team: Enterprise | the visual DAG editor, the job monitor and code-server, as a desktop app and a web app |
| **canvas** | [canvas](https://github.com/c-demone/canvas) (`@c-demone/canvas` on npm), shared with Rubix | Apache-2.0 | the themeable graph canvas both apps draw with |
| **Lux Fabric** | the Lux repository | separate product | the Rust data fabric, an optional backend for Lux ([Lux](lux.md)) |

The enterprise plug-in changes nothing in catena itself. `catena serve` looks for
installed plug-ins when it starts (Python entry points), and the plug-in replaces the
sign-in check, adds a credential vault and points the run store at Postgres through
interfaces catena publishes for that purpose (`catena.identity`, `CATENA_STORE`; see
[Multi-user servers](serve.md#multi-user-servers)). Uninstall it and the same server is a
single-user server again.

The apps never talk to Slurm or read catena's database: everything goes through the HTTP
API. So the same app works with a server on your laptop and with a team's enterprise
server; it asks the server how to sign in (`GET /api/v1/auth`) and adapts.

## Three ways to run it

**On your laptop, against a remote cluster.** The usual case for one person. Install
catena (or, later, the catena-app desktop installer, which bundles it), add a cluster
profile with `work_dir`, and log in with a Slurm token once. Jobs are submitted through
the cluster's slurmrestd and run on the cluster; logs and Lux data stay there.
→ [Remote execution](remote.md)

**On the cluster's login node.** catena gets tokens from `scontrol` itself; nothing to
log in to. → [Clusters & credentials](clusters.md)

**For a team.** One server (catena + catena-enterprise + Postgres, as a container behind
your load balancer and your single sign-on). People sign in with their organisation
account in the web app or point the desktop app at the server; their jobs run on Slurm
as their own Slurm user, and each sees their own runs. → [Enterprise edition](enterprise.md)

## Installing

| What | How, today | From v0.11 |
| --- | --- | --- |
| catena | `pip install "catena[all] @ git+https://github.com/c-demone/catena-py@v0.7.2"` | `pip install "catena[all]"` from PyPI |
| catena-enterprise | the container image, built from its repository | an image in a private registry, for licensees |
| catena-app | — (in development) | installers for macOS, Windows and Linux; the web app is served by an enterprise deployment |
| TypeScript client | from `clients/typescript` | `npm install @c-demone/catena-client` |

The extras: `catena[lux]` for Lux tables, `catena[serve]` for the HTTP API,
`catena[monitor]` for the terminal monitor, `catena[all]` for everything.

## Where to try it

[Try it on your laptop](try-it.md) runs a real Slurm cluster in Docker. The enterprise
repository has the same for the team setup: Postgres, Keycloak with two test users, and
the server, in one `docker compose up`.
