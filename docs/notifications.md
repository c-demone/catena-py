# Notifications (webhooks)
---

catena can call a webhook when a run ends, for example to post in a Slack or Teams
channel, wake a CI pipeline, or start whatever comes next.

```yaml
version: 1.0
cluster_profile: hpc
notify:
  - url: ${SLACK_WEBHOOK_URL}
    format: slack
    on: [failed]
  - url: https://ci.example.com/hooks/catena
jobs:
  ...
```

| Field | Meaning |
| --- | --- |
| `url` | where to send a POST. `${VAR}` is replaced from the environment (see below) |
| `on` | which endings to send: `completed`, `failed`, `cancelled` (default: all three) |
| `format` | `json` (default): everything below. `slack`: only `{"text": …}`, which also suits Mattermost and Teams workflows. `discord`: `{"content": …}` |

`notify:` can be a single webhook or a list.

## What's sent

```json
{
  "event": "run_finished",
  "run_id": "20261217-0102-ab12cd",
  "status": "FAILED",
  "manifest": "/home/me/project/pipeline.yml",
  "cluster": "hpc",
  "owner": "me",
  "parent_run": null,
  "submitted": 1798515720.4,
  "finished": 1798515912.9,
  "duration_seconds": 192.5,
  "jobs": {"clean": "COMPLETED", "stats": "FAILED", "report": "SKIPPED"},
  "counts": {"COMPLETED": 1, "FAILED": 1, "SKIPPED": 1},
  "text": "catena: pipeline.yml run 20261217-0102-ab12cd FAILED in 3m 12s (stats failed)"
}
```

## Who sends it

The cluster doesn't call anyone. The catena process that sees the run end sends the
webhook, once:

- `catena run --wait`, `catena status`, `catena show` or `catena monitor`, while they
  follow the run
- `catena serve`, which also checks every minute on unfinished runs that have
  webhooks, so they're sent even when nobody is watching. `--watch SECONDS` changes
  how often, and `--watch 0` turns it off. With several replicas only one of them
  checks at a time ([details](serve.md#several-replicas)).

If two processes see the run end at the same time, only one of them sends. If nothing
follows the run, the webhook goes out the next time something looks at it.

## Secrets

Webhook URLs often contain a secret. Write it as `${VAR}`: the run store keeps the
URL as written, and the secret is read from the environment of the process that
sends. That process needs the variable. For `catena serve`, set it where the server
starts.

If the variable isn't set, nothing is sent and the run gets a `notify_failed` event
naming the variable. Each webhook is tried twice. Every attempt is recorded as a
`notified` or `notify_failed` event with the webhook's host and HTTP status, never its
full URL.
