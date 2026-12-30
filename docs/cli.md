# Command line
---

Installing catena adds a `catena` command (also available as `python -m catena`).

| command | what it does |
| --- | --- |
| `catena plan MANIFEST` | validate the manifest and print the DAG; needs no cluster access |
| `catena run MANIFEST` | build and submit every job in dependency order |
| `catena run MANIFEST --wait` | …then show a live table until every job finishes; exits 1 if any job did not complete |
| `catena run MANIFEST --dry-run` | same as `plan` |
| `catena run MANIFEST --partition NAME` | run every job that doesn't name its own partition on `NAME` |
| `catena run MANIFEST --only JOBS --from-run RUN` | run only these jobs, reusing the outputs of an earlier run for the rest; `--downstream` adds every job after them ([how](operations.md#run-part-of-a-manifest)); with `--cluster local`, `--sample [MB]` reads a sample of a remote run's outputs ([how](local.md#against-a-sample-of-a-remote-runs-outputs)) |
| `catena retry RUN [--wait]` | a new run of what didn't complete, and everything after it, reusing the jobs that did ([how](operations.md#retry-from-the-failed-step)) |
| `catena cancel RUN` | cancel every unfinished job of a run |
| `catena run MANIFEST --cluster local` | run on this machine instead of a cluster ([how](local.md)) |
| `catena status RUN [--watch]` | current state of each job in a recorded run |
| `catena runs [--limit N]` | recent runs, their status and progress |
| `catena show RUN` | timeline, nodes, exit codes, CPU time and peak memory ([job monitor](monitor.md)) |
| `catena events RUN [--job J] [--json]` | everything that happened in a run |
| `catena insights [PIPELINE]` | per job: requested against used over recent runs, and recommendations; `--apply JOB`, `--reset JOB`, `--resume JOB` ([insights](insights.md)) |
| `catena logs RUN JOB [--err] [-f] [--task N]` | a job's stdout or stderr, optionally following it; `--task` picks a [job array](arrays.md)'s task |
| `catena monitor [RUN]` | interactive terminal monitor ([job monitor](monitor.md#catena-monitor)); needs `catena[monitor]` |
| `catena serve [--port 8765] [--watch 60]` | the HTTP API ([HTTP API](serve.md)); needs `catena[serve]`. `--watch` checks unfinished runs with [webhooks](notifications.md) |
| `catena session start\|list\|connect\|stop` | code-server on the cluster ([sessions](serve.md#code-server-sessions)) |
| `catena lux inspect PATH` | print a Lux object's `_lux.json` |
| `catena lux seal PATH` | seal a directory as a Lux object |
| `catena check --cluster PROFILE` | test the connection: token, controller ping, and the REST API versions slurmrestd serves |
| `catena login PROFILE [--stdin]` | store a Slurm token for a profile with `auth: token` in the OS keychain ([how](clusters.md)) |
| `catena logout PROFILE` | remove that token |
| `catena mcp` | catena's read-only tools for AI assistants over MCP ([details](mcp.md)): `--server URL`, `--token` |
| `catena audit` | who did what through `catena serve` ([audit log](audit.md)): `--since 7d`, `--actor`, `--action`, `--json` |
| `catena migrate` | bring the run store's schema up to date (`--status`, `--check`); needed before an upgrade only on servers with `CATENA_MIGRATE=check` ([how](serve.md#upgrading-the-run-store)) |
| `catena gc` | remove [code snapshots](snapshots.md#cleaning-up) no recorded run uses (`--dry-run`, `--lux-root PATH`) |
| `catena version` | print the version |

Common options:

- `--cluster PROFILE` (`plan`, `run`) – use this cluster profile instead of the manifest's; `name@config.yml` works too ([remote execution](remote.md))
- `--run-id ID` – choose the run id instead of the generated `YYYYMMDD-HHMMSS-xxxxxx`
- `--lux-root PATH` – override the manifest's `lux_root`
- `--poll SECONDS` – polling interval for `--wait` / `--watch` (default 10)
- `--log-level LEVEL` – `DEBUG`, `INFO` (default), `WARNING`, `ERROR`; before or after the command

## Logging

Output is rendered with [rich](https://github.com/Textualize/rich). Two environment variables control logging:

- `CATENA_LOG_LEVEL` – terminal log level (same as `--log-level`)
- `CATENA_LOG_DIR` – if set, full `DEBUG` logs are also written there

When using catena as a library, call `catena.lib.log.setup()` once to get the same rich output.

## Exit codes

| code | meaning |
| --- | --- |
| 0 | success |
| 1 | invalid manifest, submission error, unknown run, (with `--wait`) a job that did not complete, or a failed `check` |

## Checking a cluster

```console
$ catena check --cluster dev
✔ credentials: scontrol, Slurm user catena, expires 2026-12-03 21:02 (in 1 h)
✔ connected to http://localhost:6820
✔ controller slurm: UP
✔ API v0.0.40 is served (available: 0.0.40)
```

If the profile's `api_version` isn't one slurmrestd serves, `check` says so and lists
the ones it does. Try it on the [test cluster](development/test-cluster.md).

`RUN` is a run id, an unambiguous prefix of one, or `latest`.
