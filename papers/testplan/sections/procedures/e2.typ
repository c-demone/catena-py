// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E2",
  materials: [
    - The home lab's simulated cluster: Slurm built with `--enable-multiple-slurmd`, 64 nodes of 4 CPUs, `MaxJobCount` at least 20,000 (Appendix A).
    - catena, Snakemake with its Slurm plugin, Nextflow, all at the versions in the manifest; root on the controller for `sdiag`.
    - Cloud step only: the CycleCloud run of Appendix A.
  ],
  lab([Open a results folder and record the cluster.],
    cmd: ```sh
RUN=$(catena-bench env --exp E2 --tier nightly)
scontrol show config | grep -E 'SchedulerParameters|MaxJobCount|MaxArraySize'
```,
    record: [Run folder, the three settings.]),
  lab([Measure the floor: how fast this controller accepts jobs from a bare loop.],
    cmd: ```sh
time (for i in $(seq 1000); do sbatch --parsable --wrap true >/dev/null; done)
```,
    see: [A wall time; divide by 1,000 for the cost of one submission.],
    record: [Seconds per `sbatch`. Everything later is judged against this.]),
  lab([Generate the four DAG shapes, each in all four tools' formats.],
    cmd: ```sh
catena-bench gen dag --seed 2 --shape chain:50,fan:1x200,layers:10x20,wide:1000 \
  --job true --formats catena,sbatch,snakemake,nextflow --out /lab/e2
```,
    see: [One folder per shape with `catena.yml`, `submit.sh`, `Snakefile` and `main.nf`.],
    record: [Seed and shapes.]),
  lab([Submit every shape with every tool, five times each, interleaved, with an empty queue.],
    cmd: ```sh
sudo sdiag --reset
catena-bench run E2 --step submit --tools sbatch,catena,snakemake,nextflow \
  --reps 5 --order ABAB --out $RUN
```,
    see: [One line per run with time to the last job accepted, and the median submit latency.],
    record: [Median and p95 per tool and shape.]),
  lab([Watch a long run: start the 1,000-job wide shape with `sleep 60` jobs, then count requests for ten minutes while each tool watches it.],
    cmd: ```sh
catena-bench run E2 --step watch --shape wide:1000 --job 'sleep 60' \
  --watchers catena-status,catena-serve,snakemake,nextflow --minutes 10 --out $RUN
```,
    see: [Requests per minute per watcher, from `sdiag`'s counts by user (each watcher runs as its own user).],
    record: [Requests a minute per watcher; `slurmctld` CPU.]),
  lab([Repeat the chain of 50 with 5,000 background jobs pending.],
    cmd: ```sh
catena-bench load --pending 5000 --user bgload
catena-bench run E2 --step submit --shape chain:50 --tools sbatch,catena --reps 5 \
  --out $RUN
```,
    record: [The same medians, with the load noted.]),
  lab([Cloud only: repeat the submit and watch steps for the 200-job fan-out on CycleCloud's controller with real nodes.],
    cmd: ```sh
catena-bench run E2 --step submit,watch --shape fan:1x200 --cluster cyclecloud \
  --reps 3 --out $RUN
```,
    record: [Region, VM sizes, the same numbers.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E2 $RUN
```,
    see: [Ratios to the `sbatch` loop with 95% intervals, and requests a minute per watcher against the one-a-second bar.],
    record: [Ratios and verdicts.]),
)
