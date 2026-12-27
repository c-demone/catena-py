// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("flask", [Summary])

#lead[catena will be tested the way a lab tests a claim: write down the question and the
prediction first, measure the best existing tool on the same cluster, then measure catena,
and let a rule written in advance say whether it passed. Nearly all of it runs for free;
the paid part is two short, scripted Azure runs that delete themselves.]

#stats(
  ([12], [experiments, each with a question, hypothesis and pass rule]),
  ([CA\$0], [for everything that runs on each change and each night]),
  ([≈ CA\$7], [for one cloud campaign: a real Slurm cluster and AKS]),
  ([< CA\$20], [for every paid run from 0.9 to 1.0, one repeat included]),
)

== What the plan answers

catena already has a strong automated suite: 306 unit tests against a fake
`slurmrestd`, and CI that runs the example pipeline on a real Slurm 23.11 and 25.11 in
Docker. What it doesn't have yet is the experiment around them: how catena compares with
the tools people already use, what happens when the network or the scheduler fails at the
worst moment, how far it scales, and whether it behaves the same on a real cluster as in a
one-container one.

#table(
  columns: (auto, 1.6fr, 1fr),
  [ID], [The question], [Decides],
  [E1], [Can a crash, a dropped answer or a restarted scheduler submit a job twice, or lose one?], [0.9 bar],
  [E2], [How much does catena add to a DAG, and how hard does it lean on the scheduler?], [0.9, polling design],
  [E3], [Does data handed between Python, R, Julia and bash arrive exactly as it left?], [0.9, Lux contract],
  [E4], [Do retries, single-node runs and code snapshots repeat a run faithfully?], [0.9],
  [E5], [Do job arrays and sweeps stay fast and accurate at 10,000 tasks?], [0.9],
  [E6], [How does `catena serve` hold up with 100,000 runs and 100 live viewers?], [0.9, C-61],
  [E7], [Does a team server survive losing a replica with no lost or doubled work?], [0.9],
  [E8], [Can a secret, a token or another user's run leak anywhere?], [0.11, C-27],
  [E9], [Which Slurm, Python, Postgres and OS versions does catena really work on?], [0.11 support table],
  [E10], [Are Insights' recommendations right, and is `optimize: auto` safe?], [0.9 Insights],
  [E11], [Does the same manifest give the same result on Kubernetes?], [0.10],
  [E12], [Do both reference pipelines run end to end on real Slurm and real Kubernetes?], [0.11, C-26],
)

== The plan and the checklist

catena has a second testing document already: the hands-on validation checklist, where a
person works through every release's commands, screens and docs, and every item is ticked
before 1.0. The two do different jobs and don't repeat each other.

#cards(columns: 2,
  ("eye", [The validation checklist], [Looks and clicks. Does the terminal output read well, does the app's
    connection test explain itself, does the docs page match what ships. One section per
    release; the Linear "Human check" issues point to it.]),
  ("gauge", [This test plan], [Measures and breaks. Numbers against baselines, faults on
    purpose, scale, version matrices, real clusters. One experiment per promise, each with
    a pass rule written before it runs.]),
)

Where the checklist has a line such as "the webhook still arrives, within about 3 minutes",
this plan turns it into an experiment that repeats it a hundred times with random failures
(E7). Where an experiment finds something a person should look at, it adds a line to the
checklist.

== Where the clusters come from

#cards(columns: 3,
  ("server", [At home, free], [A four-node Slurm cluster with accounting in containers, and 64 simulated nodes for scale. Real `slurmctld`, real `slurmrestd`.]),
  ("cloud", [Azure, by the hour], [A small CycleCloud Slurm cluster with spot nodes and one GPU, and an AKS cluster on the free tier. About CA\$7 for both.]),
  ("grid", [Other clusters, later], [Only with the owner's permission, and no decision in this plan depends on one.]),
)

#callout(kind: "idea", title: [Baseline first, always])[
  Every experiment runs the same work through a hand-written `sbatch` script, Snakemake and
  Nextflow in the same session, on the same cluster, before catena. A number for catena
  alone means little; "submits a 1,000-job DAG within 10% of a bare `sbatch` loop, on the
  same controller, the same hour" means a lot.
]
