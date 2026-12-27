// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("lightbulb", [Insights and automatic tuning])

#lead[catena 0.9 turns what each job asked for and what it used into recommendations, and
with `optimize: auto` applies them. A recommendation that is wrong wastes a little; an
automatic change that is wrong kills a job. This experiment measures both before anyone
relies on them.]

#experiment("E10", [Recommendations that are right, tuning that is safe], tiers: ("change", "nightly", "cloud"), when: "0.9",
  question: [Do Insights' recommendations for memory, time and CPUs match what a careful person would set from `seff`? With `optimize: auto`, how much does catena save without causing a single out-of-memory or time-limit failure?],
  hypothesis: [Recommendations land within 10% of an expert's reading of the same history. Over 50 replayed runs with inputs that grow, `auto` cuts requested memory by at least 30% on jobs that ask for twice what they use, causes zero failures, and never sets a value below the highest peak seen.])[
  #part("Setup")[
    - Histories from a seed: 30 pipelines, each with 50 recorded runs, with jobs that ask for too much, too little and about right, and inputs that grow slowly, jump once, or stay flat.
    - Real usage from the E12 runs on CycleCloud, where Slurm's accounting reports what the jobs really used.
    - An expert's answer key: the same histories read with `seff` and `sacct` by a person, before Insights' output is seen.
    - Replays: each pipeline run again 50 times with `optimize: off`, `suggest` and `auto`, on the home cluster with accounting.
  ]
  #part("Measure and observe")[
    Each recommendation against the answer key; core-hours and memory requested, per mode;
    jobs that failed because of a tuned value (must be zero), and whether `auto` restored the
    old value and paused itself after one; every `tuned` event in the run store; queue wait,
    which smaller requests should shorten.
  ]
  #part("Baseline")[`optimize: off`, the requests as written, and `seff`'s efficiency figures as the reference for what was used.]
  #part("Pass rule")[
    #decided `auto` never goes below the highest peak seen; a failure after a change restores the old value and pauses `auto` for that job (the 0.9 design).
    #proposed Recommendations within 10% of the answer key in 90% of cases; zero failures caused by `auto`; at least 30% less memory requested on over-asking jobs.
  ]
]

#include "procedures/e10.typ"
