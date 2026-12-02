# Changelog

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
