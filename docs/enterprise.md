# Enterprise edition
---

catena Enterprise turns one `catena serve` into a server for a whole team: people sign
in with their organisation account, their jobs run on Slurm as their own Slurm user, and
everyone sees their own runs. It is a commercial plug-in, `catena-enterprise`, installed
next to catena; this page describes what it does and how it's deployed. Licensing:
c.demone@hotmail.com.

| | Community | Enterprise |
| --- | --- | --- |
| CLI, library, `catena monitor`, desktop app, every executor, the job monitor, Lux | ✓ | ✓ |
| `catena serve` for one person (desktop token) | ✓ | ✓ |
| Single sign-on (OpenID Connect: Keycloak, Microsoft Entra ID, Okta, Auth0…) | | ✓ |
| Users and roles; admins see every run | | ✓ |
| Jobs run as each signed-in user (impersonation or per-user tokens) | plug-in points only | ✓ |
| Encrypted vault for users' Slurm tokens | | ✓ |
| Postgres run store, several server replicas | | ✓ |
| Container image, deployment guide, support | | ✓ |

## How it works

```mermaid
sequenceDiagram
  participant U as catena-app
  participant I as Identity provider
  participant S as catena serve + enterprise
  participant R as slurmrestd
  U->>I: sign in (authorization code + PKCE)
  I-->>U: access token
  U->>S: POST /api/v1/runs, Bearer token
  S->>I: signing keys (cached)
  S->>S: validate token, user = alice, Slurm user = asmith
  S->>R: check account asmith exists
  S->>R: submit jobs as asmith (operator token or asmith's own)
  S-->>U: run, owned by alice
```

- **Sign-in.** catena-app signs the user in with the identity provider. The server only
  validates the access token (signature, issuer, audience, expiry); it never sees a
  password and keeps no sessions, so several replicas can share the load.
- **Who the user is on Slurm.** A claim in the token (`slurm_user`, configurable) gives
  the user's Slurm account; without it, the part of the sign-in name before `@`.
- **Roles.** `catena-admin` sees every run and the user list. An optional role can be
  required to use the server at all.
- **Jobs as the user.** Each cluster profile's [`identity`](clusters.md#multi-user-servers-identity)
  says how: `impersonate` (the server holds one Slurm operator token and submits on the
  user's behalf, after checking the user has a Slurm account) or `per_user` (each user
  stores their own Slurm token once; it's kept encrypted).
- **The server's own files stay out of reach.** A multi-user server runs only remote
  profiles, so every file a job writes is written on the cluster as that user.

How a sign-in reaches Slurm, next to the two desktop setups:

![Every sign-in ends at a real Slurm account](images/diagrams/identity-light.svg#only-light)
![Every sign-in ends at a real Slurm account](images/diagrams/identity-dark.svg#only-dark)

## Deploying

One container behind your HTTPS load balancer, Postgres, and your identity provider.

1. **Identity provider:** a public client for catena-app (authorization code + PKCE), a
   `slurm_user` claim from your directory, and the `catena-admin` role. Keycloak and
   Entra ID guides come with the package.
2. **Postgres:** a database and an owner; catena creates its tables.
3. **A vault key:** `python -m catena_enterprise keygen`, kept in your secret store.
4. **Cluster profiles:** remote profiles with `identity: impersonate` or `per_user` and
   `work_dir: /home/{user}/…`, mounted at `/home/catena/.catena/conf.yml`.
5. **Run the container** with the settings below, then
   `python -m catena_enterprise check` inside it.

| Setting | Example |
| --- | --- |
| `CATENA_STORE` | `postgresql://catena:…@db/catena?sslmode=require` |
| `CATENA_OIDC_ISSUER` | `https://sso.example.org/realms/catena` |
| `CATENA_OIDC_CLIENT_ID` | `catena` |
| `CATENA_OIDC_AUDIENCE` | the client id; Entra ID: the API's app id |
| `CATENA_OIDC_ROLES_CLAIM` | Keycloak `realm_access.roles`, Entra ID `roles` |
| `CATENA_OIDC_SLURM_USER_CLAIM` | `slurm_user` |
| `CATENA_ADMIN_ROLE`, `CATENA_ALLOWED_ROLE` | `catena-admin`, `catena-user` |
| `CATENA_SECRET_KEY` | the vault key(s), newest first |
| `CATENA_TOKEN_<PROFILE>` | the operator token of each `impersonate` profile |
| `CATENA_CORS` | `app://catena` for catena-app, and the web app's origin |

## Trying it

The package comes with a `docker compose` setup: Postgres, Keycloak with a ready realm
and two test users (alice, an admin, and bob), and the server. With the
[test cluster](try-it.md) running, alice's jobs run on it.

## API

The enterprise edition adds to the [HTTP API](serve.md#endpoints):

| Endpoint | |
| --- | --- |
| `GET /api/v1/auth` | `{"kind": "oidc", "issuer", "client_id", "scopes"}`: where clients sign in |
| `GET /api/v1/admin/users` | everyone who has signed in, roles, last seen (admins) |
| `GET /api/v1/admin/info` | the server's sign-in, vault and store settings, no secrets (admins) |

`/me` and `/me/credentials` are part of catena itself and work the same.
