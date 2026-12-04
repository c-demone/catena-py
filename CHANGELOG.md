# Changelog

## 0.3.0 – unreleased

### Changed
- License: AGPL-3.0-only with a commercial option; the `lux` package, the job driver and the examples are Apache-2.0 so code that runs in jobs is never affected ([LICENSING.md](https://github.com/c-demone/catena-py/blob/main/LICENSING.md)). v0.1.0 and v0.2.0 stay available under MIT
- Python 3.10 or newer (3.9 is end of life); CI runs 3.10, 3.12 and 3.13
- SPDX headers in every source file; `CONTRIBUTING.md` with the contributor license agreement

## 0.2.0 – 2026-12-02

Test cluster and slurmrestd compatibility. Full change record: [v0.2.0 change record](https://c-demone.github.io/catena-py/changes/v0.2.0/).

### Added
- `dev/slurm/`: one-container Slurm 23.11 test cluster (slurmrestd v0.0.40, JWT) for a laptop or small server, capped at 2 CPUs / 2 GB, with catena installed from the repo and a smoke test (`run-example.sh`)
- `catena check --cluster PROFILE`: token, controller ping and the REST API versions slurmrestd serves
- Memory with units (`512M`, `2G`) and Slurm time formats (`"01:30:00"`, `"1-00"`) in job options
- Jobs with only a `command:`
- Default job logs in `<lux_root>/<run-id>/_catena/logs/`
- Docs: *Development → Test cluster*; job option units and defaults; `catena check`
- CI/CD: `ci.yml` (tests, package build, example pipeline on the test cluster), `docs.yml` (strict build, publish from `main`), `release.yml` (a `v*` tag builds the sdist and wheel and creates the GitHub Release); README badges

### Fixed
- Request bodies for slurmrestd v0.0.39+ as a real v0.0.40 accepts them: top-level `script`, `current_working_directory`, `standard_output`/`standard_input`, `{set, number}` values for memory and time, flag lists, no `mail_type: NONE`
- Only the job options a manifest sets are sent (model defaults were rejected)
- Jobs failing at once when the working directory isn't writable
- Clear error instead of a JSON decode error when slurmrestd doesn't serve the profile's `api_version`
- `--log-level` after the subcommand; no "no module system" warning off-cluster
- Test cluster image: `slurm-wlm-jwt-plugin` (slurmctld needs it for JWT) and `file` (script type detection)
- Test cluster on cgroup v2 hosts (Docker Desktop on macOS/Windows, recent Linux, GitHub runners): controllers are delegated and `system.slice` created before slurmd starts; startup failures print the Slurm logs

### Changed
- Job stdout/stderr default to the run folder instead of the working directory

## 0.1.0 – 2026-11-29

First release of the rebuilt Python backend (pipelines, Lux hand-off, CLI). Full change record: [v0.1.0 change record](https://c-demone.github.io/catena-py/changes/v0.1.0/).

### Added
- DAG pipelines: `dependencies:` (all Slurm types) and Lux `inputs:` build a validated `TaskDAG`; jobs are submitted in topological order with real `--dependency` job ids
- Lux data hand-off between tasks in any language (`lux_root`, `inputs`, `outputs`), a job driver that seals outputs written without an SDK, and the `lux` Python package
- `catena` CLI built on rich: `plan`, `run [--wait]`, `status [--watch]`, `runs`, `lux inspect|seal`, `version`
- Run records in `~/.catena/runs/`; failed `afterok` parents cancel their children (`SKIPPED`)
- slurmrestd v0.0.39+ request bodies; `SlurmJob.state()`, `cancel()`, `payload()`
- Packaging (`catena` console script, `lux` extra), 69 unit tests, GitHub Actions CI
- Logo, icon and Electron loading screen in `static/`
- Development guide in the docs: setup, layout, testing with the fake cluster, building/publishing docs, releasing
- Docs restyled in the catena colours (light/dark), navigation tabs, home page hero and feature cards, Mermaid diagrams, copy buttons on code blocks

### Fixed
- Dependent jobs, manifest submission, monitoring and imports on current Python (setuptools, ruamel.yaml, `MODULESHOME`)
- Manifest option merging, module leakage between jobs, shell script shebangs and several smaller bugs

### Security
- Only an allowlist of environment variables is forwarded to jobs
- The Slurm JWT is no longer logged
- Private keys are written with mode 0600

### Changed
- `python -m catena <manifest>` is now `catena run <manifest>`; Python ≥ 3.9; default `api_version` 0.0.40
