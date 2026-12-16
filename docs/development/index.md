# Development
---

Everything needed to work on catena itself: setting up, the layout of the code, running and writing tests, building the docs and cutting a release.

| Page | What it covers |
| --- | --- |
| [Setup & project layout](index.md#setup) | environment, install, where things live |
| [Testing](testing.md) | the test suite, the fake Slurm cluster, writing new tests, CI |
| [Documentation](docs.md) | previewing, building and publishing this site |
| [Releasing](releasing.md) | versioning, changelog, change records, tagging, deploying docs |

## <a name="setup"></a>Setup

Requires Python ≥ 3.10 and git. Nothing here needs a Slurm cluster.

=== "pip"

    ```console
    $ git clone https://github.com/c-demone/catena-py
    $ cd catena-py
    $ python3 -m venv .venv
    $ source .venv/bin/activate
    $ pip install -e ".[all]" pytest pandas httpx
    ```

=== "poetry"

    ```console
    $ git clone https://github.com/c-demone/catena-py
    $ cd catena-py
    $ poetry install --with dev --all-extras
    $ poetry shell
    ```

Check it works:

```console
$ catena version
$ pytest -q
$ catena plan examples/3_lux_pipeline/pipeline.yml
```

!!! tip "Editable install"
    `pip install -e` links the installed package to `src/`, so code changes take effect without reinstalling. Reinstall only after changing `pyproject.toml` (dependencies, the `catena` command).

## Project layout

```
catena-py/
├── src/
│   ├── catena/
│   │   ├── __main__.py        # the `catena` CLI (argparse + rich)
│   │   ├── jobs/
│   │   │   ├── slurm.py       # SlurmJob: build, submit, state, cancel
│   │   │   └── factory.py     # Manifest, Jobs, TaskDAG, run records
│   │   ├── executors/         # Executor interface; Slurm: state, details, accounting, cancel
│   │   ├── runs.py            # Run / RunJob: refresh, events, timeline, details, logs
│   │   ├── server/            # catena serve: FastAPI app, request schemas, sessions router
│   │   ├── tui/               # catena monitor (Textual): monitor, DAG view, btop-style charts, design-system tokens
│   │   ├── graph.py           # manifest YAML <-> graph JSON (Apache-2.0)
│   │   ├── sessions.py        # code-server sessions on the cluster
│   │   ├── store.py           # SQLite run store (~/.catena/catena.db)
│   │   ├── models/            # pydantic v1 models: manifests, sbatch options, config
│   │   ├── lib/
│   │   │   ├── lux.py         # catena's side of Lux: env vars + job driver
│   │   │   ├── slurmrest.py   # small slurmrestd client (catena status, catena check)
│   │   │   ├── slurm_payload.py # job options -> slurmrestd v0.0.39+ request body
│   │   │   ├── scripts.py     # JobScript: language detection, shebangs, rendering
│   │   │   ├── modulecmd.py   # environment modules bridge
│   │   │   ├── log.py         # rich log output
│   │   │   └── yaml_loader.py # YAML + !include
│   │   └── templates/         # jinja2 template for job scripts
│   └── lux/                   # Lux v1 reference implementation (Python)
├── tests/                     # pytest suite (see Testing); tests/data: real slurmrestd answers
├── dev/slurm/                 # Docker test cluster (see Test cluster)
├── clients/typescript/        # @c-demone/catena-client (generated types + client)
├── scripts/gen_ts_client.sh   # regenerate the TypeScript types from the API
├── examples/                  # runnable examples used by the docs
├── docs/                      # this site (mkdocs)
├── static/                    # logo, icon, Electron loading screen
├── CHANGELOG.md
├── mkdocs.yml
└── pyproject.toml
```

### Core vs experimental

The core is everything the CLI and `Manifest` use: `jobs/slurm.py`, `jobs/factory.py`, `models/`, and `lib/` except the modules below.

These are **experimental**, are not imported by the core, and are not covered by tests:

| Module | Status |
| --- | --- |
| `lockbox/` | secrets store prototype; depends on packages not in `pyproject.toml` |
| `lib/monitor.py` | aiomonitor/daemon job monitor prototype |
| `lib/functions.py`, `lib/client.py` | helpers for remote submission |
| `jobs/callback.py` | function-as-job prototype |

Don't import them from core code without bringing them up to the same standard (dependencies declared, tests written).

## How a run flows through the code

```mermaid
flowchart TD
    A["catena run manifest.yml<br/>(__main__.py)"] --> B["Manifest.load()<br/>YAML → JobManifest → JobDefinitions"]
    B --> C["TaskDAG<br/>validate edges, cycles"]
    C --> D["Manifest.build_jobs()<br/>one SlurmJob per definition"]
    D --> E["JobScript renders script<br/>lux.wrap_script adds the driver"]
    E --> F["Jobs.submit()<br/>topological order"]
    F --> G["SlurmJob.submit()<br/>--dependency from parent ids<br/>POST job/submit"]
    G --> H["Manifest.save_run()<br/>~/.catena/runs/&lt;id&gt;.json"]
    H --> I["Jobs.wait() / catena status<br/>GET job/{id}, cancel SKIPPED"]
```

## Conventions

- **Style:** follow the surrounding code; type hints on public functions; docstrings on public classes and functions (they're rendered on the Reference pages by mkdocstrings).
- **Terminal output:** use rich for anything shown to users, and loguru (`from loguru import logger`) for library logging; never `print` from library code. Never log secrets such as the Slurm JWT.
- **Pydantic:** the models use the pydantic v1 API (`.dict()`, `__root__`, `validator`).
- **Branches:** work on a branch named for the change or release (e.g. `v0.2.0`), open a PR into `main`.
- **Commits:** authored as `c-demone <c.demone@hotmail.com>`, no co-author trailers:

    ```console
    $ git config user.name c-demone
    $ git config user.email c.demone@hotmail.com
    ```
