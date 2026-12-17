# catena-app
---

!!! note "Version 0.1"
    catena-app lives in its own repository,
    [c-demone/catena-app](https://github.com/c-demone/catena-app); its documentation lives
    here, with the rest of catena's. Version 0.1 bundles catena 0.7.1.

catena-app is catena's desktop and web app: where you build pipelines as projects,
pick a cluster, run them and watch them live.

- **Nothing else to install.** The desktop installers (macOS, Windows, Linux) carry
  catena inside and start it for you.
- **Clusters page.** Add a cluster, test it step by step, sign in; pick the cluster and
  partition wherever something runs.
- **Sign in once.** On a team server, sign in with your organisation's account (Entra
  ID, Okta, Keycloak…); your jobs run as your own Slurm account.
- **Live run monitor.** The pipeline as a graph with each job's state, its details and
  logs, as in `catena monitor`, in the app.
- **Projects** (0.2). Drag tasks onto a canvas and connect them; each task's code comes
  from GitHub, the project or the cluster; a file browser across all of them.
- **code-server** (0.3). Edit a task's code in VS Code in the browser, inside the app, with
  Open Remote - SSH to the cluster.

| Version | Delivers | Needs catena |
| --- | --- | --- |
| 0.1 | installers with catena inside; connections and sign-in; Clusters page and cluster picker; runs list; live run monitor with logs, events, cancel | 0.6.2 |
| 0.2 | projects; the editor on the canvas; tasks from GitHub; the file browser; submit and re-run on a chosen cluster | 0.7.0 |
| 0.3 | code-server as the editor; Open Remote - SSH | 0.7.0 |
| 0.4 | timeline, Lux data preview, resource graphs; auto-update; the web build for enterprise | 0.7.x |

How it's built: [Design](design.md).

## Install

Download the installer for your computer from the
[releases](https://github.com/c-demone/catena-app/releases): `.dmg` for macOS (Apple
silicon or Intel), `.exe` for Windows, `.AppImage` or `.deb` for Linux. catena is inside;
the app starts it when it opens. The installers aren't code-signed yet: macOS asks you to
confirm in *System Settings → Privacy & Security* the first time, Windows in the
*SmartScreen* prompt (*More info → Run anyway*).

The app keeps its settings, its connections and catena's log in your user data folder
(`~/Library/Application Support/catena` on macOS, `%APPDATA%\catena` on Windows,
`~/.config/catena` on Linux). Clusters and runs are catena's own, in `~/.catena`, so
the app, the CLI and `catena monitor` see the same ones.

## Connections

*This computer* is the catena inside the app: it runs on the clusters you add, as you.
To use a team server ([enterprise edition](../enterprise.md)), choose *Connections → Add
team server* and give its address. The app checks the server's catena version and how it
signs in, then:

- **Your organisation's account:** *Sign in* opens your browser at your identity
  provider; when you're done there, the app is signed in. It renews the sign-in on its own.
- **A token:** paste the token the server's admin gave you.

Sign-ins and tokens are kept encrypted with your system's keychain.

For the app to talk to a team server, the server has to accept the app's origin:
`CATENA_CORS=app://catena` (with the web app's origin, if any, comma-separated). The app
says so when it's missing.

## Versions

Each catena-app release bundles one catena release, and works with servers running a range
of catena versions:

| catena-app | Bundles catena | Works with servers running |
| --- | --- | --- |
| 0.1.0 | 0.7.1 | 0.6.2 up to 0.8 |

catena's patch releases (0.6.x) only add to the API, so an older app keeps working with a
newer server in the same minor version; breaking changes wait for the next minor version,
and the range moves with it. When the app opens a server outside its range, it says whether
to upgrade the server or the app.

How they're kept in step: catena-app's `package.json` pins the catena it bundles and the
range. CI checks that the TypeScript client it compiles against is that catena's, that the
pin is inside the range, and that the catena release has the frozen build for every OS;
the release workflow checks each frozen build against the release's checksums before
packing it.
