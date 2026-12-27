// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("compass", [What the results decide])

#lead[Each experiment exists to settle something on the way to 1.0. This section lists
what, which Linear issue it feeds, and the few choices the plan can't make by itself.]

== Decisions waiting on results

#table(
  columns: (1.7fr, auto, auto),
  [Decision], [From], [Needed by],
  [Whether catena tags jobs so a lost answer can't submit twice], [E1], [0.9],
  [How catena asks Slurm about a run: one call per job, or one per run], [E2], [0.9],
  [The type losses, if any, the Lux docs must name; the shared conformance suite], [E3], [0.9 (C-20)],
  [The overhead budgets CI enforces from 0.9 on], [E2, E4, E5], [0.9],
  [Indexes or query changes the run store needs at 100,000 runs; CI on Postgres], [E6], [0.9 (C-61)],
  [Whether the watcher's lease timing is right for teams], [E7], [0.9],
  [What the security review fixes before release], [E8], [0.11 (C-27)],
  [The "Works with" table in the 1.0 docs], [E9], [0.11 (C-28)],
  [Whether `optimize: auto` ships on or stays opt-in, and its margins], [E10], [0.9 (C-63)],
  [Whether the Kubernetes executor is ready for 1.0], [E11], [0.10 (C-34, C-65)],
  [The release-candidate bar: both pipelines on real clusters], [E12], [0.11 (C-26)],
  [The benchmark chapter of the catena and LUX white paper], [E2, E5, E12], [After 1.0 (C-96)],
)

== Choices for the maintainer

#let choice(n, title, body, rec) = block(breakable: false, above: 12pt, below: 4pt, {
  grid(columns: (20pt, 1fr), column-gutter: 8pt, align: (center + horizon, left + horizon),
    box(width: 18pt, height: 18pt, radius: 9pt, fill: cyan, align(center + horizon, text(size: 8.5pt, weight: 800, str(n)))),
    text(size: 10.5pt, weight: 800, title))
  v(4pt)
  block(inset: (left: 28pt), {
    body
    v(2pt)
    text(weight: 700, fill: teal, [Recommendation: ]); rec
  })
})

#choice(1, [When to write the harness], [
  `catena-bench` is the largest piece of work here, and catena work is paused until Rubix v1
  and then LUX. The LUX bench already has most of what it needs: seeded generators, A, B
  ordering, results folders, verdicts and a results paper.
], [write `catena-bench` when catena work resumes, starting from a copy of the LUX bench's
runner, with catena's experiment files. E1's ten-job fault run and E6's Postgres CI job are
small enough to add to catena-py's CI before then.])

#choice(2, [The proposed numbers in the pass rules], [
  Every bar marked proposed is a starting guess.
], [keep them as written for the first baseline week, then fix each one from what the
baselines show, and record the change beside the rule.])

#choice(3, [Where the nightly tier runs], [
  A home Linux machine costs nothing a month; a rented spot VM costs about CA\$24. The same
  machine can serve LUX and catena on alternate nights.
], [one home machine for both projects, with catena's jobs after LUX's on the nights they
share.])

#choice(4, [Which region for the paid runs], [
  East US has some of the lowest prices and T4 spot capacity; Canada Central is closer, its
  on-demand VMs cost a little more, and it may not offer the GPU as spot.
], [East US. The data is public and nothing about the results depends on where they ran.])

#choice(5, [Before the first paid run], [
  Every price comes from a third-party tracker, and the GPU's spot capacity varies.
], [check each price in the Azure pricing calculator, request spot quota for the `NCASv3_T4`
family if the subscription has none, and set the CA\$25 budget alert before creating
anything.])
