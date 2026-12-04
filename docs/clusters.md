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

## Try it with the test cluster

The [test cluster](development/test-cluster.md) publishes slurmrestd on
`127.0.0.1:6820`, so you can use catena from your own machine:

```yaml
# ~/.catena/conf.yml on your laptop
clusters:
  dev-remote:
    api_host: 127.0.0.1
    api_version: '0.0.40'
    auth: token
```

```console
$ docker compose exec slurm scontrol token username=catena lifespan=86400 | catena login dev-remote --stdin
$ catena check --cluster dev-remote
```

Jobs submitted from outside the cluster run in the job's `current_directory`. Set it
(and `standard_out` / `standard_error`) to paths that exist on the cluster until
v0.3.0 handles this for you.
