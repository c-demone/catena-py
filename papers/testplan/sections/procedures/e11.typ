// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E11",
  materials: [
    - catena 0.10 with the Kubernetes executor _(planned)_ and a Kubernetes cluster profile (a kubeconfig context and a namespace).
    - k3s with Kueue and an NFS provisioner at home (Appendix A); Argo Workflows installed in its own namespace.
    - Cloud step only: the AKS run of Appendix A.
  ],
  lab([Open a results folder and check both clusters.],
    cmd: ```sh
RUN=$(catena-bench env --exp E11 --tier nightly)
catena check --cluster k3s && catena check --cluster dev
kubectl get clusterqueue,localqueue -A
```,
    see: [Both checks pass; one `ClusterQueue` with an 8-CPU quota and a `LocalQueue` in your namespace.],
    record: [k3s, Kueue and catena versions.]),
  lab([Run the demo on Slurm and on k3s, and compare outputs byte for byte.],
    cmd: ```sh
catena run dev/slurm/example/demo.yml --cluster dev --wait --run-id e11-slurm
catena run dev/slurm/example/demo.yml --cluster k3s --wait --run-id e11-k3s
catena-bench check E11 --same-outputs e11-slurm e11-k3s
```,
    see: [`identical` for every output.],
    record: [Outputs that differ, if any.]),
  lab([Run the 1,000-task array as an Indexed Job and compare task states with Kubernetes'.],
    cmd: ```sh
catena run /lab/e5/count-1000/catena.yml --cluster k3s --wait --run-id e11-array
kubectl get jobs -n <namespace> -o wide
catena-bench check E11 --states e11-array
```,
    see: [One Indexed Job with 1,000 completions; `0 mismatches`.],
    record: [Mismatches; makespan.]),
  lab([Time overhead per job: the 50-job chain with plain Jobs, Argo Workflows and catena, five times each.],
    cmd: ```sh
catena-bench run E11 --step overhead --shape chain:50 --tools k8s-jobs,argo,catena \
  --reps 5 --out $RUN
```,
    record: [Median seconds from ready to pod start, per tool.]),
  lab([Push past the quota: submit three pipelines at once that need 24 CPUs in total.],
    cmd: ```sh
catena-bench run E11 --step quota --pipelines 3 --cpus 8 --out $RUN
kubectl get workloads -A
```,
    see: [Kueue admitting one pipeline's jobs at a time; the others waiting, shown as pending in catena.],
    record: [Peak CPUs admitted (must stay at or under 8).]),
  lab([Make a job run out of memory on each scheduler and compare what catena reports.],
    cmd: ```sh
catena-bench run E11 --step oom --clusters dev,k3s --out $RUN
```,
    see: [On both: the job failed, with a reason that says it ran out of memory.],
    record: [The two messages.]),
  lab([Cloud only: repeat steps 2, 4 and 5 on AKS with the spot pool.],
    cmd: ```sh
catena-bench run E11 --cluster aks --step outputs,overhead,quota --reps 3 --out $RUN
```,
    record: [The same values; any spot eviction and what catena showed.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E11 $RUN
```,
    record: [Verdicts.]),
)
