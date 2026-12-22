# Releasing
---

catena uses [semantic versioning](https://semver.org/): **major** for breaking changes, **minor** for new features, **patch** for fixes.

## Checklist

1. **Branch.** Create a branch named for the release from `main`:

    ```console
    $ git checkout main && git pull
    $ git checkout -b v1.1.0
    ```

2. **Bump the version** in both places:

    - `pyproject.toml` → `version = "1.1.0"`
    - `src/catena/__init__.py` → `__version__ = "1.1.0"`

    If dependencies changed, refresh the lock file with `poetry lock`.

3. **Update `CHANGELOG.md`.** Add a section at the top with *Added*, *Fixed*, *Security* and *Changed* as needed.

4. **Write a change record** in `docs/changes/v1.1.0.md` and add it to `nav:` under *Releases*. Copy the structure of [v0.1.0](../changes/v0.1.0.md):

    - summary, type and risk
    - new features, bug fixes, security, breaking changes
    - what wasn't changed
    - testing done
    - steps before merging, and rollback

    The change record doubles as the pull request description.

5. **Check everything:**

    ```console
    $ pytest -q
    $ mkdocs build --strict
    $ catena version
    ```

    and, for anything touching submission, run the example pipeline on the [test cluster](test-cluster.md) (CI does this too).

6. **Commit and push** (authored as `c-demone <c.demone@hotmail.com>`, no co-author trailers):

    ```console
    $ git push -u origin v1.1.0
    ```

7. **Open a pull request** into `main` with the change record as the description. Wait for CI to pass.

8. **Merge and tag.** Pushing the tag does the rest:

    ```console
    $ git checkout main && git pull
    $ git tag -a v1.1.0 -m "catena v1.1.0"
    $ git push origin v1.1.0
    ```

## What the workflows do

| Workflow | When | What |
| --- | --- | --- |
| `ci.yml` | every push to `main` or a `v*` branch, every PR | `pytest` on Python 3.10 / 3.12 / 3.13 / 3.14; builds the sdist and wheel and runs `catena version` from the wheel; starts the [test cluster](test-cluster.md) with Slurm 23.11 and 25.11 and runs the example pipeline on the cluster and from outside it |
| `docs.yml` | PRs and pushes to `main` that touch the docs or code | `mkdocs build --strict`; on `main`, publishes to GitHub Pages (`gh-pages` branch) |
| `release.yml` | a `v*` tag | runs `ci.yml`, checks the tag matches the version in `pyproject.toml` and `__init__.py`, builds the sdist and wheel, runs `sidecar.yml`, and creates the GitHub Release with everything attached, `SHA256SUMS.txt` and that version's `CHANGELOG.md` section as notes. Tags with a suffix (`v1.1.0-rc.1`) become pre-releases |
| `sidecar.yml` | from `release.yml`; PRs that change `packaging/` | the frozen catena that catena-app bundles (`packaging/sidecar/catena.spec`, PyInstaller), built on Linux x64, macOS arm64 and x64 and Windows x64, each started and called once by `packaging/sidecar/smoke.py` |
| `docs-pdf.yml` | from `release.yml` once the release exists; by hand; PRs that touch the docs | typesets the docs as two PDF books (*User Guide*, *Design and Development*) and every booklet in `papers/`, and attaches them to the release with `docs-SHA256SUMS.txt`. Run it by hand from Actions with a tag (and optionally a branch to build from) to rebuild and replace that release's PDFs only |

So a release fails early if you forget to bump the version or write the changelog
section. If it fails after the tag is pushed, fix it on `main`, delete the tag
(`git push --delete origin v1.1.0 && git tag -d v1.1.0`), and tag again.

To typeset the PDFs yourself: `python3 papers/build.py --version 1.1.0 --out dist` (needs
[pandoc](https://pandoc.org/installing.html) and `pip install -r papers/requirements.txt`;
see `papers/handbook/README.md`).

The README badges show the state of `ci.yml` and `docs.yml` on `main` and the
latest release.

## Installing a release

Users install a tagged release straight from GitHub:

```console
$ pip install "catena[lux] @ git+https://github.com/c-demone/catena-py@v1.1.0"
```
