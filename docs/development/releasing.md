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

    and, for anything touching submission, run the example pipeline on a real cluster ([how](testing.md#testing-against-a-real-cluster)).

6. **Commit and push** (authored as `c-demone <c.demone@hotmail.com>`, no co-author trailers):

    ```console
    $ git push -u origin v1.1.0
    ```

7. **Open a pull request** into `main` with the change record as the description. Wait for CI to pass.

8. **Merge, tag and publish:**

    ```console
    $ git checkout main && git pull
    $ git tag -a v1.1.0 -m "catena v1.1.0"
    $ git push origin v1.1.0
    $ mkdocs gh-deploy --force
    ```

    Optionally create a GitHub release from the tag and paste the changelog section into it.

## Installing a release

Users install a tagged release straight from GitHub:

```console
$ pip install "catena[lux] @ git+https://github.com/c-demone/catena-py@v1.1.0"
```
