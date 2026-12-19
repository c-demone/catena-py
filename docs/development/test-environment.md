# Test environment (macOS)
---

Everything you need to try a release by hand on a MacBook: a real Slurm cluster in
Docker, catena from the repository, the desktop app, and optionally a team server with
sign-in. The same steps work on Linux; Windows notes are in [Test cluster](test-cluster.md).

The automated tests ([Testing](testing.md)) need none of this.

## What you need

| | Version | Install |
| --- | --- | --- |
| Docker Desktop | 4.30 or later; Apple silicon or Intel | <https://www.docker.com/products/docker-desktop/>; Settings → Resources: at least 4 CPUs and 6 GB memory (the cluster takes 2 GB, the team server stack another 2 GB) |
| Homebrew | any | <https://brew.sh> |
| Python | 3.10–3.13 | `brew install python@3.12` |
| Node.js | 20 or 22 (only for the app from source) | `brew install node@22` |
| git, ssh | as shipped with macOS | |

Clone the repositories side by side:

```console
$ mkdir -p ~/src && cd ~/src
$ git clone https://github.com/c-demone/catena-py
$ git clone https://github.com/c-demone/catena-app
$ git clone https://github.com/c-demone/catena-enterprise     # private: team server only
```

## 1. The Slurm cluster

```console
$ cd ~/src/catena-py/dev/slurm
$ cp ~/.ssh/id_ed25519.pub ssh/me.pub         # so catena can read its files over ssh
$ docker compose up -d --build               # first time: ~2 minutes
$ docker compose logs -f                     # wait for "ready: jobs run as 'catena'"
```

No ssh key yet? `ssh-keygen -t ed25519` makes one. Check the pieces:

```console
$ docker compose exec -u catena slurm bash -l /data/dev/slurm/run-example.sh   # inside
$ ssh -p 2222 catena@127.0.0.1 hostname                                      # answers "slurm"
```

The second command also records the cluster's host key, which catena needs because it
never answers ssh prompts. Slurm 25.11 instead of 23.11:
`SLURM_BASE=ubuntu:26.04 SLURM_TAG=25.11 docker compose up -d --build`.

## 2. catena on your Mac

```console
$ cd ~/src/catena-py
$ python3.12 -m venv ~/.venvs/catena && source ~/.venvs/catena/bin/activate
$ pip install -e ".[all]" pytest
$ catena version
```

A profile for the cluster, used the way a laptop uses a real one (remote):

```yaml
# ~/.catena/conf.yml
clusters:
  dev-remote:
    api_host: 127.0.0.1
    api_version: '0.0.40'          # '0.0.44' for Slurm 25.11
    auth: token
    work_dir: /home/catena/catena
    ssh_files: -p 2222 catena@127.0.0.1
```

```console
$ cd ~/src/catena-py/dev/slurm
$ docker compose exec slurm scontrol token username=catena lifespan=604800 \
    | catena login dev-remote --stdin
$ catena check --cluster dev-remote
$ catena run example/pipeline.yml --cluster dev-remote --wait
$ catena logs latest clean                 # read over ssh
```

The token lasts a week; run the `scontrol token` line again when it runs out.

## 3. The desktop app

**From a release** (what users get): download the `.dmg` for your Mac (arm64 for Apple
silicon) from <https://github.com/c-demone/catena-app/releases>. The app isn't signed
yet, so the first time: right-click it in Applications → Open → Open. It carries its
own catena, so steps 1–2 aren't needed to use it, only to have a cluster.

Each app release works with a range of catena versions (Connections shows it). To try a
new catena in the app before an app release bundles it, run the app from source:

**From source**, with the catena from step 2:

```console
$ cd ~/src/catena-app
$ npm install
$ CATENA_BIN=~/.venvs/catena/bin/catena npm run dev
```

If the app says the catena version isn't supported, the app's `catena.supports` range
in `package.json` hasn't caught up yet; for local testing only, widen it there (for
example `">=0.6.2 <0.9.0"`) and don't commit it.

In the app: Clusters → add `dev-remote` (or it shows the one from `conf.yml`) → Test
connection → paste the token → open a project folder with a `catena.yml` → Run.

## 4. A team server (optional)

Postgres, Keycloak (sign-in) and the enterprise server in one Compose file. Needs access
to catena-enterprise.

```console
$ cd ~/src/catena-enterprise/deploy
$ export CATENA_SECRET_KEY=$(python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
$ export CATENA_TOKEN_DEV=$(cd ~/src/catena-py/dev/slurm && docker compose exec -T slurm scontrol token username=slurm lifespan=604800 | cut -d= -f2)
$ docker compose up -d --build
```

| | |
| --- | --- |
| API and its docs | <http://localhost:8765/api/v1/docs> |
| Keycloak admin | <http://localhost:8080> (admin / admin) |
| Test users | `alice`, `bob` (password = user name); `alice` is an admin |

`CATENA_TOKEN_DEV` is the Slurm operator's token, so the server can submit as each user
(profile `dev`, `identity: impersonate`). The cluster has accounts `alice` and `bob` to
match the Keycloak users; their jobs write to `/home/alice/catena` and `/home/bob/catena`.

In the app: Connections → Add → `http://localhost:8765` → sign in as alice. Jobs go to
the Docker cluster through `host.docker.internal`.

To try per-user ssh keys: as alice, `POST /api/v1/me/ssh-keys/dev` (API docs page, or the
app), then add the `authorized_keys` line it returns to alice's account on the cluster:

```console
$ cd ~/src/catena-py/dev/slurm
$ echo 'restrict ssh-ed25519 AAAA… catena:alice@dev' | docker compose exec -T -u alice slurm \
    bash -c 'cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys'
```

Then set alice's own `ssh_files` (from inside Docker the cluster's ssh is
`host.docker.internal:2222`): `PUT /api/v1/me/clusters/dev` with
`{"ssh_files": "-o StrictHostKeyChecking=accept-new -p 2222 alice@host.docker.internal"}`.
Her runs' logs are now read with her key, as alice.

## 5. An AI assistant (optional)

`catena mcp` with Claude Desktop: add to
`~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{ "mcpServers": { "catena": { "command": "/Users/you/.venvs/catena/bin/catena", "args": ["mcp"] } } }
```

and restart Claude Desktop. Ask it "what was my last catena run and did it pass?".
More clients: [AI assistants](../mcp.md).

## Reset

| To | Run |
| --- | --- |
| stop, keep everything | `docker compose stop` (in `dev/slurm` and `deploy`) |
| start over | `docker compose down -v` in both, `rm -rf ~/.catena` |
| a fresh token | the `scontrol token` line from step 2 |
| free the disk | `docker image rm catena-dev-slurm:23.11 catena-dev-slurm:25.11` and `docker builder prune` |
