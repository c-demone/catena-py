// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("dag", [Submitting a pipeline])

#lead[Everything else in catena rests on one promise: the DAG in the manifest becomes
exactly those jobs in Slurm, in the right order, once. These two experiments check that
promise under failure, then check what keeping it costs the user and the scheduler.]

#experiment("E1", [Each job submitted exactly once], tiers: ("change", "nightly", "cloud"), when: "0.9",
  question: [Can a crash of catena, an answer lost on the network, a stopped `slurmrestd`, a restarted controller or an expiring token submit a job twice, lose one, or leave a run that says something different from Slurm?],
  hypothesis: [No. Across 200 injected faults of each kind, no job of a run appears twice in `sacct`, every job Slurm ran is in the run store, and every interrupted run either finishes or says plainly what is missing and how `catena retry` recovers it.])[
  #part("Setup")[
    - A 100-job DAG (ten layers of ten, mixed `afterok` and `afterany`) from a seed, every job a short script that writes one Lux output.
    - Faults at five points: `kill -9` of the `catena` process at a random moment during submission; `toxiproxy` in front of `slurmrestd` closing the connection after the request arrives but before the answer leaves (the classic double-submit); `slurmrestd` stopped for 30 seconds; `slurmctld` restarted mid-run; a Slurm token that expires 60 seconds into the run.
    - In the cloud campaign, a spot node evicted while a job runs on it.
  ]
  #part("Measure and observe")[
    Jobs of the run that appear more than once in `sacct` (must be zero); jobs Slurm ran that
    the run store doesn't know (orphans, must be zero or reported by `catena status`); jobs
    that never ran; whether `catena status` agrees with `sacct` at the end; what each error
    message says; whether `catena retry` after each fault completes the run with no job run
    twice.
  ]
  #part("Baseline")[
    The `sbatch` script and Snakemake under the same faults. Neither is expected to be
    perfect: a killed `sbatch` loop leaves half a pipeline, and the comparison shows which
    failures catena handles that a script doesn't.
  ]
  #part("Pass rule")[
    #decided Every failed or cancelled run can be completed by `catena retry`, reusing what completed (the 0.7 operations promise).
    #proposed Zero duplicates and zero unreported orphans in 1,000 faults, before 0.9. A miss on the dropped answer means catena tags each job with its run and job name in Slurm's `comment` and checks for it before submitting again.
  ]
]

#include "procedures/e1.typ"

#experiment("E2", [What catena adds, and what the scheduler pays], tiers: ("change", "nightly", "cloud"), when: "0.9",
  question: [How long does catena take to submit a DAG compared with a bare `sbatch` loop, Snakemake and Nextflow, and how many requests does it make of `slurmctld` while a large run is watched?],
  hypothesis: [Submitting is within 25% of the `sbatch` loop at every shape up to 1,000 jobs, because both make one request per job. Watching is the risk: at one request per job per poll, a 1,000-job run asks `slurmctld` 100 times a second, far above Snakemake's and Nextflow's one query per check.])[
  #part("Setup")[
    Four DAG shapes from a seed: a chain of 50, a fan-out of 1 to 200, ten layers of 20, and a
    wide graph of 1,000 independent jobs. Jobs are `true` (to time the machinery alone) and
    `sleep 60` (to time watching). On the 64-node simulated cluster at home; once in the cloud
    on CycleCloud's real controller. One setting repeats the chain with 5,000 jobs of
    background load pending, because real queues are never empty.
  ]
  #part("Measure and observe")[
    Time from the command to the last job accepted; each job's submit latency (median and
    p95); orchestration overhead, the makespan minus the critical path of the jobs' own run
    times; `slurmctld` requests per minute by user and type from `sdiag` while the run is
    watched by `catena status --watch`, by `catena serve` with the monitor open, and by each
    baseline; `slurmrestd` and `slurmctld` CPU; catena's own CPU and memory.
  ]
  #part("Baseline")[The `sbatch` loop as the floor; Snakemake and Nextflow on the same DAGs; `sdiag` with nothing running as the scheduler's idle rate.]
  #part("Pass rule")[
    #proposed Submission within 25% of the `sbatch` loop at every shape, and orchestration overhead under 2 seconds per layer.
    #proposed While a 1,000-job run is watched, catena's requests to `slurmctld` average under one a second. A miss means 0.9 asks for all of a run's jobs in one call (the jobs list with its `update_time` filter) instead of one call per job.
  ]
]

#include "procedures/e2.typ"
