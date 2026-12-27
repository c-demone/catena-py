// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("compass", [How each experiment runs])

#lead[A benchmark that can't fail proves nothing. Each experiment states what it expects
before it runs, uses the same harness and statistics as every other, and records enough
about the cluster that someone else could repeat it and get the same answer.]

#fig("method", [The loop every experiment follows. The pass rule is written with the hypothesis, before the first run, so a result can't be explained away afterwards.])

== The parts of an experiment

#table(
  columns: (auto, 1fr),
  [Part], [What it holds],
  [*Question*], [The one thing we need to know, in plain words.],
  [*Hypothesis*], [A prediction with a number in it that the run could prove wrong.],
  [*Setup*], [Scripted steps from a clean cluster: pipelines, versions, settings. No hand tuning between runs.],
  [*Measure*], [The numbers recorded, and the observations to write down even when they aren't numbers.],
  [*Baseline*], [The same work through `sbatch`, Snakemake or Nextflow, run in the same session; or, where no tool compares, the cluster's own floor.],
  [*Pass rule*], [The bar, marked as set by the roadmap or proposed here, and what happens on a miss.],
)

== Rules for honest numbers

- *Repeat.* At least five runs per setting at home and three in the cloud. Report the median, the 95th percentile and the spread; never the best run.
- *Interleave.* Run baseline and catena alternately (A, B, A, B), so a busy controller or a slow disk hits both equally. Throw away a warm-up run.
- *Empty queue, named.* Start each run with an empty queue and say so, or name the background load (E2 runs some settings with a busy queue on purpose).
- *Compare ratios, with confidence.* Judge catena by the ratio of its median to the baseline's, with a 95% bootstrap interval. A pass needs the whole interval to clear the bar.
- *Same scheduler settings.* Every tool sees the same `slurm.conf`, the same partition and the same account. Note `SchedulerParameters`, `MaxArraySize` and `MaxJobCount` in the record, because they change results.
- *Record the cluster.* Every run writes a manifest: Slurm version and API versions served, nodes and their sizes, the catena commit, each baseline's version, and for cloud runs the region, VM sizes and price paid (Appendix B).
- *Same pipelines, from a seed.* Synthetic DAGs and data come from generators with a fixed seed, so a re-run submits the same graph and reads the same bytes.

#callout(kind: "why", title: [Why so strict])[
  catena 1.0 freezes API v1, and the 0.9 release decides how catena asks Slurm about its jobs
  (E2). If the baselines are noisy or flattering, the wrong design is frozen with it. A
  little care now saves arguing with CI for years.
]

== Following a lab procedure

Each experiment ends with a lab procedure, written the way a university chemistry lab is:
the materials and prerequisites first, then numbered steps in order. Every step gives the
exact command, what you should see if it went right, and what to write in the record sheet
(Appendix B). Do the steps in order, don't skip a "you should see" check, and if something
looks different, stop and write down what you saw before changing anything.

#table(
  columns: (auto, 1fr),
  [Convention], [Meaning],
  [`catena …`], [The catena command line as released in 0.8. Commands marked _(planned)_ arrive with the release named on the experiment.],
  [`catena-bench …`], [The test harness this plan asks for, written alongside 0.9 on the model of the LUX bench: it generates DAGs and data from seeds, runs each tool in A, B order, collects samples and `sdiag` counters, and writes the files in Appendix B.],
  [`<angle brackets>`], [A value to fill in: a host, a token, a run id.],
  [`$RUN`], [The results folder for this run: `results/<experiment>/<date>_<commit>_<tier>`.],
  [`$A`, `$T`], [A server's API address (`http://127.0.0.1:8765/api/v1` on a team server) and a bearer token, as in the validation checklist.],
  [Appendix A], [The setup recipes: the home Slurm cluster, simulated nodes, faults, the baselines, k3s with Kueue, a CycleCloud run and an AKS run that delete themselves, the sweeper and the budget.],
)

== What gets kept

Each run writes its raw samples as Parquet and a short summary to a results folder named for
the experiment, the date and the commit. The nightly tier draws a trend chart per experiment,
so a slow drift shows up as a line, not as a surprise at release time. A failed pass rule
files an issue with the run attached; a surprise that isn't a failure becomes a new question.
The numbers that survive a release become the benchmark chapter of the planned catena and
LUX white paper (C-96).
