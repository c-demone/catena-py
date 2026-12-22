// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E10",
  materials: [
    - catena 0.9 with Insights _(planned)_; the home four-node cluster with accounting (`SLURM_ACCOUNTING=1`).
    - The harness's history generator, and a blank answer-key sheet per pipeline.
    - After E12: the CycleCloud runs' accounting records, copied home.
  ],
  lab([Open a results folder and generate the histories.],
    cmd: ```sh
RUN=$(catena-bench env --exp E10 --tier nightly)
catena-bench gen history --seed 10 --pipelines 30 --runs 50 --out /lab/e10
```,
    record: [Seed; how many jobs over-ask, under-ask and are about right.]),
  lab([Before looking at Insights, write the answer key from `seff` and `sacct` for ten of the pipelines.],
    cmd: ```sh
catena-bench seff-report /lab/e10 --pipelines 10 > $RUN/seff.txt
```,
    see: [Per job: requested and peak memory, time used against the limit, CPU efficiency.],
    record: [Your recommended memory, time and CPUs per job on the answer-key sheet.]),
  lab([Load the histories into a store and ask Insights for its recommendations.],
    cmd: ```sh
catena-bench load-history /lab/e10 --store $RUN/e10.db
CATENA_STORE=sqlite:$RUN/e10.db catena insights <pipeline> --json   # (planned)
```,
    see: [Per job: requested against used, and a recommendation with its reason.],
    record: [Recommendations for the ten answer-key pipelines.]),
  lab([Replay each pipeline 50 times in each mode, with its inputs growing as the history says.],
    cmd: ```sh
catena-bench run E10 --step replay --modes off,suggest,auto --runs 50 --cluster lab \
  --out $RUN
```,
    see: [Per run: core-hours, memory requested, failures and their cause, `tuned` events.],
    record: [Totals per mode; any failure in `auto` and what catena did next.]),
  lab([Force the worst case: one job whose input doubles without warning, in `auto` mode.],
    cmd: ```sh
catena-bench run E10 --step jump --mode auto --out $RUN
catena events latest --json | jq 'select(.kind == "tuned")'
```,
    see: [Either no failure (the margin held) or one failure, followed by the old value restored and `auto` paused for that job.],
    record: [What happened, in order.]),
  lab([Cloud only: after E12, repeat step 3 on the real usage from CycleCloud.],
    cmd: ```sh
catena-bench load-history results/E12/<run>/accounting.json --store $RUN/real.db
CATENA_STORE=sqlite:$RUN/real.db catena insights <pipeline>   # (planned)
```,
    record: [Recommendations that differ from the home lab's for the same jobs.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E10 $RUN --answer-key $RUN/answer-key.csv
```,
    record: [Verdicts.]),
)
