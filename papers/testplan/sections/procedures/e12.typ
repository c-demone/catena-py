// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E12",
  materials: [
    - A personal Azure subscription used for nothing else, with the CA\$25 budget alert set (Section 13); the Azure CLI signed in; `kubectl`.
    - The CycleCloud and AKS recipes of Appendix A, and the sweeper running at home.
    - Both reference pipelines, to be written under `examples/reference/` for C-26 and C-108 _(planned)_, and last night's scaled reference run from the home lab.
    - catena-app installed on your laptop.
  ],
  lab([Open a results folder and confirm the subscription and the budget.],
    cmd: ```sh
RUN=$(catena-bench env --exp E12 --tier cloud)
az account show --query '{name:name, id:id}' -o table
az consumption budget list --query '[].{name:name, amount:amount}' -o table
```,
    see: [The test subscription's name, and the budget.],
    record: [Subscription name (not its id), date, start time.]),
  lab([Create the CycleCloud cluster, which deletes itself when the script exits.],
    cmd: ```sh
catena-bench cloud up cyclecloud --region eastus --max-nodes 8 --gpu 1 --hours 6 \
  --out $RUN
catena check --cluster cyclecloud
```,
    see: [The script's resource group name, then `catena check` passing against the scheduler's `slurmrestd`.],
    record: [Resource group, Slurm version, spot prices shown by `az`.]),
  lab([Run the HPC sweep, and evict a spot node while its array runs.],
    cmd: ```sh
catena run examples/reference/sweep/catena.yml --cluster cyclecloud --run-id \
  e12-sweep &
sleep 600; catena-bench cloud evict --random-node cyclecloud
wait; catena status e12-sweep
```,
    see: [Tasks on the evicted node ending as `NODE_FAIL` or requeued; the run either finishing or stopping with those tasks named.],
    record: [What happened; whether `catena retry` was needed.]),
  lab([Run the AI pipeline, including the GPU variant.],
    cmd: ```sh
catena run examples/reference/ai/catena.yml --cluster cyclecloud --wait --run-id \
  e12-ai
catena show e12-ai
```,
    see: [Every job `COMPLETED`; `catena show` with real CPU time and peak memory from accounting.],
    record: [Wall time, core-hours, GPU minutes.]),
  lab([Open catena-app, connect to the cluster, and watch a run of the sweep live.],
    see: [The graph filling in, logs from a task, the run ending.],
    record: [Anything that looked wrong, for the validation checklist.]),
  lab([Copy results and accounting home, compare with the reference, and let the cluster delete itself.],
    cmd: ```sh
catena-bench cloud fetch cyclecloud --runs e12-sweep,e12-ai --accounting --out $RUN
catena-bench check E12 --reference results/E12/<last night's run> $RUN
catena-bench cloud down cyclecloud
```,
    see: [`sweep: identical` and the model's error against the reference; then `ResourceGroupNotFound` for the group.],
    record: [Verdicts; time the group was deleted.]),
  lab([Create the AKS cluster and repeat steps 3 and 4 on it.],
    cmd: ```sh
catena-bench cloud up aks --region eastus --spot-nodes 4 --hours 4 --out $RUN
catena run examples/reference/sweep/catena.yml --cluster aks --wait --run-id \
  e12-sweep-k8s
catena run examples/reference/ai/catena.yml --cluster aks --wait --run-id e12-ai-k8s
catena-bench cloud fetch aks --runs e12-sweep-k8s,e12-ai-k8s --out $RUN && \
  catena-bench cloud down aks
```,
    record: [The same values for AKS.]),
  lab([The next day, read the real cost of both runs and judge the experiment.],
    cmd: ```sh
catena-bench cloud cost --since <start date> --tag purpose=catena-test --out $RUN
catena-bench check E12 $RUN
```,
    see: [Cost per resource group in CAD.],
    record: [Cost of each run, against Section 13's estimate.]),
)
