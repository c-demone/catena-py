# Audit Log

`catena serve` records who did what through it: every change, and every admin call it
refused. Security teams use it to answer "who cancelled this run?" or "who changed that
cluster?", and to keep a copy in their SIEM.

## What's recorded

| Action | When |
| --- | --- |
| `runs.submit`, `runs.retry`, `runs.cancel` | a run is started, retried or cancelled (with the manifest, cluster, partition or jobs) |
| `clusters.add`, `clusters.replace`, `clusters.delete` | an admin changes a cluster profile (the names of the fields, never their values) |
| `clusters.token.store`, `clusters.token.delete` | a token is kept in, or removed from, this computer's keychain |
| `credentials.store`, `credentials.delete` | a user stores or removes their own Slurm token on a team server |
| `ssh_keys.create`, `ssh_keys.delete` | a user makes or removes their own ssh key for a cluster ([details](remote.md#logs-on-a-team-server-your-own-ssh-key)) |
| `me.clusters.set` | a user sets their own values for a shared cluster ([details](clusters.md#on-a-team-server-profiles-in-the-run-store)) |
| `auth.sign_in` | someone signs in (recorded by the sign-in plug-in, e.g. catena Enterprise) |
| any of these with outcome `denied` | the call was refused, e.g. a user who isn't an admin tried to change a cluster |
| `audit.read` (denied) | a user who isn't an admin tried to read the log |

Each entry has the time, the user (`actor`), the action, what it acted on (`target`),
the outcome (`ok`, `denied` or `failed`), details, and the address the call came from
(`X-Forwarded-For` first, behind a proxy). Tokens, passwords and other secret values are
never recorded.

## Reading it

```console
$ catena audit --since 2d
when                 who        action           target                  outcome  from
2026-12-19 10:42:11  alice      runs.cancel      20261219-1031-ab12cd    ok       10.4.2.17
2026-12-19 10:31:02  alice      runs.submit      20261219-1031-ab12cd    ok       10.4.2.17
2026-12-18 16:05:40  bob        clusters.add     gpu                     denied   10.4.2.30
```

`--actor alice`, `--action runs` (an area) or `--action runs.cancel`, and `--json` for
JSON lines, oldest first.

Over HTTP, `GET /api/v1/audit` takes the same filters (`since`, `until`, `actor`,
`action`, `limit`) and `format=jsonl`. On a team server only admins can read it.

## Sending it to a SIEM

Set `CATENA_AUDIT_LOG` in the server's environment and every entry is also appended to
that file as one JSON line, the moment it happens. `CATENA_AUDIT_LOG=-` writes to
standard output instead, where container platforms collect it. A log shipper (Fluent
Bit, Vector, the Splunk forwarder, the Azure Monitor agent) takes it from there.

```json
{"id": "9f1c…", "ts": 1798714931.2, "actor": "alice", "action": "runs.cancel",
 "target": "20261219-1031-ab12cd", "outcome": "ok", "detail": {"jobs": 2},
 "source": "10.4.2.17"}
```

Entries stay in the run store; how long to keep them is up to your SIEM for now.
Retention settings in catena come after 1.0.
