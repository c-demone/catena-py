// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("scale", [The baselines])

#lead[catena is judged against what a Slurm user would otherwise do. Each baseline gets the
same pipeline, the same partition and an honest configuration, set once in the harness and
not tuned between runs.]

== Who catena is measured against

#cards(columns: 2,
  ("terminal", [A hand-written `sbatch` script], [The floor. A bash script that submits each job with
    `sbatch --parsable` and chains them with `--dependency=afterok:<ids>`. Nothing watches
    the run afterwards. Whatever catena adds over this is catena's overhead.]),
  ("flow", [Snakemake with its Slurm executor], [The most common workflow tool on Slurm clusters. Rules
    become `sbatch` jobs through the `snakemake-executor-plugin-slurm`, which checks on them
    with `sacct`. Data passes as files named in the rules.]),
  ("dag", [Nextflow with its Slurm executor], [The other common choice. Processes become `sbatch` jobs;
    Nextflow checks on them with `squeue` and passes data as files through its work folder.]),
  ("server", [Slurm's own tools], [For questions with no workflow tool to compare: `sacct`,
    `squeue` and `sdiag` for what the scheduler saw, `seff` for what a job used, `sbatch --array`
    for arrays.]),
)

Airflow and Prefect are also used for pipelines, but neither runs on Slurm natively, so they
belong in the planned white paper's wider comparison (C-96), not in a test of catena itself.
On Kubernetes (E11), the baselines are a plain Kubernetes Job and Argo Workflows.

#fig("polls", [How each tool asks Slurm about its jobs, as their documentation describes it. E2 measures what each one really sends. catena 0.8 asks once per job on every poll, which is cheap for ten jobs and may not be for a thousand.])

== Configured fairly

#table(
  columns: (auto, 1fr),
  [Tool], [Setting used, the same in every run],
  [`sbatch` script], [One `sbatch --parsable` per job in topological order; dependencies by job id.],
  [Snakemake], [The current release with the Slurm executor plugin; `--jobs` at least as large as the widest layer; default status checks, recorded in the manifest.],
  [Nextflow], [The current release with `executor = 'slurm'`; `queueSize` at least as large as the widest layer; default `pollInterval` and `queueStatInterval`, recorded.],
  [catena], [The release under test; `--poll` at its default of 10 seconds unless the step varies it.],
)

Every tool's version and every setting above goes into the run's manifest. A baseline that
fails a step (Nextflow refusing a manifest shape, say) is recorded as a failure of that tool,
not dropped.

== What a pipeline looks like in each

The same three-job pipeline, written four ways, is the harness's first test of itself: all
four must produce the same output files before any timing is trusted.

```yaml
# catena
jobs:
  - clean:
      job_script: clean.py
      outputs: {rates: {kind: table}}
  - model:
      job_script: model.R
      inputs: {rates: clean.rates}
      outputs: {fit: {kind: table}}
  - report:
      job_script: report.sh
      inputs: {fit: model.fit}
```

```sh
# sbatch
a=$(sbatch --parsable clean.sbatch)
b=$(sbatch --parsable --dependency=afterok:$a model.sbatch)
sbatch --parsable --dependency=afterok:$b report.sbatch
```

The Snakemake and Nextflow versions live beside these in the harness, generated from the
same DAG description, so the four never drift apart.
