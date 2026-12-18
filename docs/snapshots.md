# Code Snapshots

Every run keeps a copy of the code it ran. When a result looks wrong a week later,
`catena show <run>` tells you exactly which files produced it, even if you have
edited them since.

## What happens

When you run a manifest, catena copies the project's files: everything in the
manifest's folder except

- `.git` and other tool folders (`__pycache__`, `.venv`, `node_modules`, `.catena`, …)
- anything the project's `.gitignore` names
- the Lux data folder, if it sits inside the project
- the patterns in the manifest's `snapshot.exclude`

The copy is named after a hash of the files' names and contents, and stored once
in `<lux_root>/_code/<hash>/`. Running the same code again stores nothing new;
change one file and the next run gets a new snapshot.

```console
$ catena show latest
run 20261218-101502-a1b2c3 · COMPLETED · cluster dev
…
data /shared/lux/20261218-101502-a1b2c3
code /shared/lux/_code/5e0c2f9a7d41b8e3 (14 files, 0.2 MB)
```

The run record (`GET /runs/{id}`, field `code`) has the hash, the number of files,
their total size and the list of files with each one's size and SHA-256.

### Runs on this machine or a shared filesystem

catena writes the snapshot folder itself when it submits the run. Jobs still start
in the project folder, as before; the snapshot is the record of what ran.

### Remote runs

On a [remote](remote.md) profile your project isn't on the cluster, so the
snapshot travels with the jobs. The first jobs of the run (the ones that don't
wait for another job) carry it as a compressed archive in their driver script.
The first to start unpacks it into `<lux_root>/_code/<hash>/`; the others find it
there.

Each run then gets its own copy at `<lux_root>/<run>/_catena/code`, and **jobs start
there** instead of in `work_dir`. So scripts can use the project's other files
(`import mylib`, `config/params.yml`) by relative path, and files a job writes
there never change the snapshot. A job that sets its own `current_directory` keeps
it.

A job that waits for the code and never sees it (5 minutes) fails with exit code 6.

## Size limit

A snapshot over the limit stops the run before anything is submitted, and the
message names the biggest files. The limit is, in order:

1. `snapshot.max_mb` in the manifest
2. the environment variable `CATENA_SNAPSHOT_MAX_MB`
3. 50 MB

Data rarely belongs in a snapshot: add the folder to `.gitignore` or to
`snapshot.exclude`, and pass it to jobs through [Lux](lux.md) or a path on the
cluster instead.

```yaml
cluster_profile: dev
snapshot:
  max_mb: 200              # this project ships model weights with its code
  exclude: [notebooks/, '*.csv']
jobs:
  - …
```

`snapshot: {enabled: false}` runs without one.

`catena plan` takes the snapshot too (without storing it), so code over the
limit shows up before you run.

## Cleaning up

Snapshots are shared between runs, so removing a run's data doesn't remove its
code. `catena gc` removes the snapshots that no recorded run uses:

```console
$ catena gc --dry-run
would remove /shared/lux/_code/0f3e9b1c22aa7d10 (1.4 MB)
1 snapshot(s), 1.4 MB would be freed
$ catena gc
```

It only touches Lux roots on this machine (or a filesystem it shares), and leaves
snapshots made in the last hour alone. Snapshots on remote clusters are kept for
now.
