# Contributing to catena

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Before you start

- For anything bigger than a small fix, open an issue first so we can agree on
  the approach.
- The [development guide](https://c-demone.github.io/catena-py/development/)
  covers setup, the code layout, testing (including the Docker test cluster) and
  the release process.

## Pull requests

1. Branch from `main`.
2. Add or update tests; `pytest -q` must pass. For changes to job submission,
   run the example on the test cluster (`dev/slurm`). To try a release by hand on a Mac
   (cluster, app, team server), follow docs/development/test-environment.md.
3. Update the docs and `CHANGELOG.md` when behaviour changes.
4. Start new source files with the SPDX header for the part they belong to
   (see [LICENSING.md](LICENSING.md)):

    ```python
    # SPDX-FileCopyrightText: 2026 Your Name
    # SPDX-License-Identifier: AGPL-3.0-only
    ```

    Use `Apache-2.0` for files under `src/lux/`, `examples/` and
    `dev/slurm/example/`, and for `src/catena/lib/lux.py`, `src/catena/identity.py`
    and the TypeScript client in `clients/typescript/`.
5. Diagrams in the docs are SVG files drawn in `scripts/diagrams.py` (light and
   dark), never Mermaid or other diagram code blocks. Add a function, run
   `python scripts/diagrams.py` and commit the SVGs.

## Contributor license agreement

catena is offered under the AGPL and under a commercial license. To keep that
possible, contributors sign a contributor license agreement (CLA) before their
first pull request is merged. You keep the copyright in your contribution; the
CLA gives the project the right to distribute it under both licenses. You'll
be asked to sign it on your first pull request.
