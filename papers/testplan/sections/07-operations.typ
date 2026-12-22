// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("reuse", [Day-to-day operations])

#lead[The 0.7 and 0.8 releases gave catena retries, single-node runs, job arrays and code
snapshots. Each one is a promise to repeat work faithfully or to do a lot of it at once.
These two experiments check both kinds.]

#experiment("E4", [Retries, reuse and snapshots repeat a run], tiers: ("change", "nightly", "cloud"), when: "0.9",
  question: [When a run is retried, or one node is run with `--from-run`, does catena re-run exactly the jobs that need it and reuse the rest untouched? Does the same code always give the same snapshot, and how much do snapshots cost on a real repository?],
  hypothesis: [A retry re-runs only the failed job and everything after it, and reused outputs are byte-identical before and after. The same files give the same hash on Linux and macOS, and a snapshot of a 40 MB, 5,000-file project takes under 5 seconds to make and under 30 seconds to reach a remote cluster.])[
  #part("Setup")[
    - The 100-job DAG from E1 with one job set to fail on its first attempt, and the demo pipeline from `dev/slurm/example`.
    - `catena retry`, `catena run --only <job> --from-run latest` and `--downstream`, ten times each.
    - Snapshots of four real repository shapes: a small script folder, a 40 MB project with 5,000 files, the same project with a 30 MB data file left in by mistake (over the 50 MB default limit), and one with a `.gitignore` that excludes most of it.
    - Remote snapshots over ssh to the home cluster and, in the cloud, to CycleCloud's NFS.
  ]
  #part("Measure and observe")[
    Jobs that ran again but didn't need to (must be zero); jobs that needed to and didn't;
    BLAKE3 of every reused output before and after; the snapshot hash for the same tree on two
    machines; time and bytes to make and to send a snapshot; what the size limit's refusal says;
    `catena gc` removing only unused snapshots.
  ]
  #part("Baseline")[
    Snakemake's rerun of incomplete jobs and Nextflow's `-resume` on the same failure. For
    snapshots, `git archive` of the same commit as the size and time floor.
  ]
  #part("Pass rule")[
    #decided Completed jobs show as `REUSED` and are not run again; jobs start in the run's own copy of the code (0.7 and 0.8).
    #proposed Zero unneeded re-runs and zero changed bytes in reused outputs over 100 retries; snapshot hashes equal across operating systems; snapshot time within 2× of `git archive`.
  ]
]

#include "procedures/e4.typ"

#experiment("E5", [Arrays and sweeps at scale], tiers: ("change", "nightly", "cloud"), when: "0.9",
  question: [Does a job array of 10,000 tasks submit, show and finish as fast and as accurately as a plain `sbatch --array`, and do catena's monitor, API and `catena show` stay quick while it runs?],
  hypothesis: [One array becomes one Slurm submission whatever its size, so submitting 10,000 tasks takes under 2 seconds. Per-task states match `sacct` exactly, and the run's detail answers in under a second at 10,000 tasks.])[
  #part("Setup")[
    Arrays of 100, 1,000 and 10,000 tasks (`MaxArraySize` raised to 10,001), plain counts and
    parameter sweeps, with `array_parallel` at 64 and unlimited. Tasks sleep for a random 1 to
    30 seconds from a seed; 1% fail on purpose. On the 64-node simulated cluster; in the cloud,
    a 500-task sweep on eight spot nodes.
  ]
  #part("Measure and observe")[
    Submit time; time from the first task starting to the last finishing, against `sbatch
    --array` of the same tasks; tasks whose state in catena differs from `sacct` at any check
    (must be zero at the end); response time of `GET /runs/{id}`, the graph and `catena show`
    while the array runs; whether `catena logs --task` finds the first failed task.
  ]
  #part("Baseline")[`sbatch --array` with the same throttle; Snakemake, which by default submits one job per task; Nextflow with `array` set on the process.]
  #part("Pass rule")[
    #proposed Submission under 2 seconds at every size; makespan within 5% of `sbatch --array`; the run's detail under 1 second (p95) at 10,000 tasks; zero state mismatches when the array ends.
  ]
]

#include "procedures/e5.typ"
