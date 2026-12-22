// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E5",
  materials: [
    - The 64-node simulated cluster with `MaxArraySize=10001` and `MaxJobCount=20000` in `slurm.conf` (restart `slurmctld` after the change).
    - `catena serve` running against it, so the API can be timed while arrays run.
    - Cloud step only: the CycleCloud run with eight spot nodes.
  ],
  lab([Open a results folder and check the array limits.],
    cmd: ```sh
RUN=$(catena-bench env --exp E5 --tier nightly)
scontrol show config | grep -E 'MaxArraySize|MaxJobCount'
```,
    see: [`MaxArraySize = 10001`, `MaxJobCount = 20000`.],
    record: [Both values.]),
  lab([Generate the arrays: plain counts and sweeps, at three sizes, in each tool's format.],
    cmd: ```sh
catena-bench gen array --seed 5 --tasks 100,1000,10000 --fail 1% --sleep 1-30 \
  --kinds count,sweep --formats catena,sbatch,snakemake,nextflow --out /lab/e5
```,
    record: [Seed and sizes.]),
  lab([Submit and run each size with each tool, three times, interleaved.],
    cmd: ```sh
catena-bench run E5 --step run --tools sbatch,catena,snakemake,nextflow --reps 3 \
  --out $RUN
```,
    see: [Submit time and makespan per run. Snakemake at 10,000 tasks may take far longer to submit; let it finish.],
    record: [Median submit time and makespan per tool and size.]),
  lab([While a 10,000-task array runs, time the API and the command line every 10 seconds.],
    cmd: ```sh
catena run /lab/e5/count-10000/catena.yml --cluster lab --run-id e5-big &
catena-bench probe --run e5-big --every 10 --calls run,graph,show --out $RUN
```,
    see: [Response times for `GET /runs/e5-big`, the graph endpoint and `catena show`; a node reading "N of 10000 tasks done".],
    record: [p95 of each call.]),
  lab([When it ends, compare every task's state with `sacct`, and find the first failed task's log.],
    cmd: ```sh
catena-bench check E5 --states e5-big
catena logs e5-big count --err | head -5
```,
    see: [`0 mismatches`; the log of the first failed task.],
    record: [Mismatches; the task number `catena logs` chose.]),
  lab([Cloud only: a 500-task sweep across eight spot nodes, with `array_parallel: 64`.],
    cmd: ```sh
catena run /lab/e5/sweep-500/catena.yml --cluster cyclecloud --wait
```,
    see: [CycleCloud adding nodes as tasks queue, then removing them when idle.],
    record: [Makespan, nodes used, any eviction.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E5 $RUN
```,
    record: [Verdicts.]),
)
