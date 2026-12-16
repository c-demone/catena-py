# Clusters and credentials
---

catena talks to each cluster through its `slurmrestd`. Clusters are described as
**profiles** in `~/.catena/conf.yml`; each profile says where slurmrestd is and how
catena gets a Slurm token (JWT) for it.

```yaml
version: 1.0
clusters:
  hpc:                        # on the cluster's login node
    api_host: slurm-head.example.org
    api_version: '0.0.40'
    auth: scontrol            # default

  hpc-remote:                 # the same cluster, from a laptop
    api_host: slurm-rest.example.org
    api_proto: https
    api_port: '443'
    api_version: '0.0.40'
    auth: token
```

| key | default | meaning |
| --- | --- | --- |
| `api_host` | — | slurmrestd host name |
| `api_proto` | `http` | `http` or `https` |
| `api_port` | `6820` | slurmrestd port |
| `api_version` | `0.0.40` | REST API version; `catena check` lists the ones served |
| `auth` | `scontrol` | how catena gets a token: `scontrol` or `token` (below) |
| `user` | the token's user | Slurm user name sent with the token |
| `token_lifespan` | `7200` | seconds, for tokens catena asks `scontrol` for |
| `tls_verify` | `true` | `true`, `false`, or a path to your site's CA bundle (`.pem`) |
| `ssh_tunnel` | — | `user@login-node`: reach slurmrestd through an ssh tunnel ([remote execution](remote.md)) |
| `work_dir` | — | a folder on the cluster; setting it makes this a **remote** profile ([remote execution](remote.md)). `{user}` becomes the Slurm user: `/home/{user}/catena` |
| `log_dir` | `work_dir` | where job logs go for a remote profile (must exist); `{user}` works here too |
| `identity` | `shared` | on a multi-user server: whose Slurm identity jobs run as: `shared`, `impersonate` or `per_user` ([below](#multi-user-servers-identity)) |
| `verify_user` | `auto` | with `impersonate`: check the user has a Slurm account first: `auto` (when the cluster has accounting), `always`, `never` |
| `ssh_files` | `ssh_tunnel` | `user@login-node`: read logs and driver events of remote runs over ssh ([job monitor](monitor.md#remote-runs)) |

Pick a profile with `cluster_profile:` in a manifest, or `--cluster` on the command
line. `name@/path/to/conf.yml` uses a profile from another config file.

## `auth: scontrol` — on the cluster

catena runs `scontrol token` itself and renews the token before it expires. One
token is shared by every job of a run. Use this on a login node or inside the
[test cluster](development/test-cluster.md).

## `auth: token` — anywhere else

For catena on a laptop, a desktop app or a server outside the cluster. You get a
token once on the cluster and give it to catena:

```console
# on the cluster (a week; your site may cap the lifespan)
$ scontrol token lifespan=604800
SLURM_JWT=eyJhbGciOiJIUzI1NiIs...

# on your laptop
$ catena login hpc-remote
Paste a Slurm token for hpc-remote (on the cluster: scontrol token lifespan=604800)
token:
✔ saved for hpc-remote: keychain, Slurm user chris, expires 2026-12-10 19:02
$ catena check --cluster hpc-remote
✔ credentials: keychain, Slurm user chris, expires 2026-12-10 19:02
✔ controller slurm-head: UP
✔ API v0.0.40 is served (available: 0.0.40)
```

`catena login` stores the token in the OS keychain (macOS Keychain, Windows
Credential Manager, Secret Service on Linux); it is never written to a file or
logged. Paste the whole `SLURM_JWT=…` line or just the token. `catena logout
hpc-remote` removes it.

catena looks for a profile's token in this order:

1. `$CATENA_TOKEN_<PROFILE>`: the profile name upper-cased, `-` and `.` as `_`
   (`CATENA_TOKEN_HPC_REMOTE`). Use this in CI or on a machine without a keychain.
2. the OS keychain (`catena login`)
3. `$SLURM_JWT`

A stored token can't renew itself: when it expires, `catena check` and `catena run`
say so and you log in again. The Slurm user name comes from the token (its `sun`
claim) unless the profile sets `user`.

!!! note "Where to get tokens"
    `scontrol token` needs Slurm's JWT authentication (`AuthAltTypes=auth/jwt`),
    which slurmrestd needs anyway. Sites often limit token lifespans or let only
    administrators issue tokens for other users; ask yours how long a token may
    live. Signing in through your organisation (OIDC) instead of pasting tokens is
    planned.

## Running from outside the cluster

A profile with `auth: token` and a `work_dir` lets catena run anywhere and submit to
the cluster: see [Remote execution](remote.md) for the setup on both sides.

## Multi-user servers: `identity`

On your own machine catena always acts as you, and `identity` changes nothing. Behind a
multi-user `catena serve` (the enterprise edition, with single sign-on), each request
comes from a signed-in user, and `identity` says how that user's jobs reach Slurm:

| `identity` | Jobs run as | The profile's token | Users do |
| --- | --- | --- | --- |
| `shared` | the profile's user | any token | nothing; everyone shares one Slurm identity (fine for a team account) |
| `impersonate` | the signed-in user | a Slurm **operator's** token (SlurmUser or root), sent with the user's name in `X-SLURM-USER-NAME` | nothing |
| `per_user` | the signed-in user | none: each user's own token from the server's vault | store their token once: `scontrol token lifespan=…` on a login node, then `PUT /api/v1/me/credentials/<cluster>` (catena-app does this for them) |

The Slurm user name comes from the identity provider (a claim the administrator picks,
such as `preferred_username`) and defaults to the sign-in name.

`impersonate` needs slurmrestd to trust the operator's token for other users: Slurm's
`auth/jwt` does this for tokens of `SlurmUser` or root. Keep that token in the server's
environment or secret store, never in a manifest.

Slurm accepts a job for a user name it doesn't know and runs it as `nobody`, where it
stays pending. So before submitting as a user, catena asks Slurm's accounting
(`GET /slurmdb/…/user/<name>`) whether the account exists, and refuses with a clear
message if it doesn't. `verify_user` controls this: `auto` (the default) checks when the
cluster has accounting and goes ahead when it can't tell; `always` refuses when it can't
check; `never` skips it. Answers are kept for ten minutes.

```yaml
clusters:
  hpc:
    api_host: slurm-rest.example.org
    auth: token                 # the operator token: $CATENA_TOKEN_HPC on the server
    identity: impersonate
    work_dir: /home/{user}/catena
```

A multi-user server only runs **remote** profiles (with `work_dir`), so every file a job
writes is written on the cluster as that user, never on the server. Use `{user}` in
`work_dir` so each user gets their own folder.
