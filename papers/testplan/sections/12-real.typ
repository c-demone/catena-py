// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("cloud", [Real clusters, end to end])

#lead[The last experiment is the one the roadmap names for the release candidate: both
reference pipelines, end to end, on a real Slurm cluster and on Kubernetes (issue C-26).
Everything before it isolated one promise; this one asks whether they hold together on
machines that come and go.]

#experiment("E12", [Both reference pipelines, on real clusters], tiers: ("nightly", "cloud"), when: "0.11",
  question: [Do the AI pipeline and the HPC sweep run end to end on a CycleCloud Slurm cluster and on AKS, survive a spot eviction, give the same answer as the home lab, and cost what this plan says?],
  hypothesis: [Both pipelines finish on both clusters, each with at most one `catena retry` after an eviction; the sweep's results match the home lab's exactly and the model's error is within 1% of it; one full campaign costs under CA\$10.])[
  #part("Setup")[
    - *The AI pipeline* (from C-108's shortlist, on open data): a job array downloads and cleans one month of public taxi trip records per task in Python; R fits the demand statistics; Python trains a forecasting model, on the GPU node for the image variant; a bash step writes the report. Data goes from job to job through Lux; the data itself is downloaded from its source by the pipeline and never stored in the repository, as C-108's licence rule says.
    - *The HPC sweep*: a parameter sweep of a small simulation as a job array of 500 tasks, an aggregation step, and a report. No data to download, so its result can be compared exactly.
    - The home lab runs both at a tenth of the size the night before, as the reference.
    - In the cloud: the CycleCloud run and the AKS run of Appendix A, each in its own resource group, one after the other.
  ]
  #part("Measure and observe")[
    Pipeline result and wall time per cluster; spot evictions seen and what catena did; jobs
    retried; the sweep's output hash against the home lab's (scaled run) and the model's error
    against it; queue waits as CycleCloud adds nodes; the cost of each run the next day from
    Azure Cost Management; catena-app connected to each cluster, watching a run live, with
    anything that looked wrong written down for the validation checklist.
  ]
  #part("Baseline")[
    The same two pipelines written for Snakemake on the CycleCloud cluster, run once, for the
    white paper's comparison (C-96). Their outputs must match catena's.
  ]
  #part("Pass rule")[
    #decided Both reference pipelines run on a real Slurm cluster and on Kubernetes before 1.0 (C-26).
    #proposed At most one retry per eviction; the sweep's results identical to the reference; a campaign under CA\$10.
  ]
]

#include "procedures/e12.typ"
