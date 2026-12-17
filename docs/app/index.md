# catena-app
---

!!! note "In development"
    catena-app is being built in its own repository,
    [c-demone/catena-app](https://github.com/c-demone/catena-app). Its documentation lives
    here, with the rest of catena's. Version 0.1 is planned to need catena 0.6.2.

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
