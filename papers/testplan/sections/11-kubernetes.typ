// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("pod", [Kubernetes])

#lead[catena 0.10 adds a third executor: the same manifest runs on Slurm or Kubernetes, and
the cluster profile picks which. "The same" is the claim to test, along with what a pod
costs in start-up time compared with a Slurm job.]

#experiment("E11", [One manifest, two schedulers], tiers: ("nightly", "cloud"), when: "0.10",
  question: [Does a manifest that runs on Slurm give the same outputs, states, logs and usage on Kubernetes with Kueue, and how much does catena add per job compared with a plain Kubernetes Job and Argo Workflows?],
  hypothesis: [The demo pipeline's Lux outputs are byte-identical on the Docker Slurm cluster, k3s and AKS. Arrays become Indexed Jobs with the same per-task states. catena's overhead per job is within 20% of Argo Workflows', and Kueue's quotas are never exceeded.])[
  #part("Setup")[
    - The demo pipeline and the E3 type matrix, with `container:` naming one image used on both schedulers.
    - k3s with Kueue at home, a `ClusterQueue` with a quota of 8 CPUs, an NFS volume for Lux data; on AKS the same, with a spot node pool.
    - E5's array of 1,000 tasks, as one Indexed Job.
    - Runs as the user's namespace and service account, signed in through the same OIDC as the team server.
  ]
  #part("Measure and observe")[
    BLAKE3 of every output on each scheduler; per-job time from "ready to run" to the pod
    starting; makespan; CPU and memory reported by the job driver against Kubernetes' own
    metrics; whether a job that exceeds its memory limit shows the same reason on both
    schedulers; Kueue admissions against the quota.
  ]
  #part("Baseline")[A plain Kubernetes Job per step, chained by a script, as the floor; Argo Workflows running the same DAG; the Slurm result from the Docker test cluster as the reference for outputs.]
  #part("Pass rule")[
    #decided The same manifest runs on Slurm or Kubernetes; Kubernetes is tested on k3s in CI and on AKS (the 0.10 roadmap).
    #proposed Identical outputs on all three; overhead per job within 20% of Argo; zero quota overruns; out-of-memory reported the same way on both schedulers.
  ]
]

#include "procedures/e11.typ"
