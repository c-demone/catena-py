// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E4",
  materials: [
    - The home lab's four-node cluster, a remote profile `lab-remote` with `work_dir` and `ssh_files` (as `dev-remote` in the test environment guide), and the E1 DAG.
    - A Mac and a Linux machine with catena at the same commit, for the hash comparison.
    - `b3sum`, `git`.
  ],
  lab([Open a results folder.],
    cmd: ```sh
RUN=$(catena-bench env --exp E4 --tier nightly)
```,
    record: [Run folder, commit, date.]),
  lab([Run the DAG with one job that fails on its first attempt, then hash every output.],
    cmd: ```sh
catena run /lab/e1/catena.yml --cluster lab --wait --run-id e4-first; echo $?
catena-bench hash-outputs e4-first > $RUN/before.b3
```,
    see: [A non-zero exit, one job `FAILED`, its descendants skipped, the rest `COMPLETED`.],
    record: [Jobs completed, failed, skipped.]),
  lab([Retry it, and check what ran again.],
    cmd: ```sh
catena retry e4-first --wait --run-id e4-retry
catena status e4-retry
catena-bench check E4 --reran e4-first e4-retry --hashes $RUN/before.b3
```,
    see: [Completed jobs shown as `REUSED`; the harness reports `0 unneeded re-runs, 0 changed outputs`.],
    record: [Re-run counts and any changed hash.]),
  lab([Run one node, then that node with everything after it, from the earlier run.],
    cmd: ```sh
catena run /lab/e1/catena.yml --cluster lab --only l5j3 --from-run e4-retry --wait
catena run /lab/e1/catena.yml --cluster lab --only l5j3 --downstream --from-run \
  e4-retry --wait
```,
    see: [First one job, then that job and its descendants; inputs read from `e4-retry`.],
    record: [Jobs run each time.]),
  lab([Repeat steps 2 to 4 automatically, 100 times with a different failing job each time.],
    cmd: ```sh
catena-bench run E4 --step retry-loop --reps 100 --out $RUN
```,
    record: [Totals of unneeded re-runs and changed outputs.]),
  lab([Snapshot the four repository shapes on Linux and on the Mac, and compare hashes and times.],
    cmd: ```sh
catena-bench run E4 --step snapshots --repos small,project-40m,stray-data,ignored \
  --reps 5 --out $RUN           # on each machine, then:
catena-bench check E4 --hashes-linux $RUN/linux.json --hashes-mac $RUN/mac.json
```,
    see: [Equal hashes for each shape; `stray-data` refused before submitting, naming the 30 MB file.],
    record: [Hashes equal or not; median seconds per shape; the refusal's wording.]),
  lab([Send a snapshot to a remote cluster and time it, against `git archive` of the same commit.],
    cmd: ```sh
catena-bench run E4 --step remote-snapshot --cluster lab-remote --repo project-40m \
  --reps 5 --out $RUN
```,
    see: [The first job's start time minus the command's start, per run; the snapshot folder under `_code/<hash>/` on the cluster.],
    record: [Seconds to reach the cluster, bytes sent.]),
  lab([Clean up unused snapshots.],
    cmd: ```sh
catena gc --dry-run; catena gc; catena show e4-retry | grep code
```,
    see: [Unused snapshots listed, then removed; the run's own snapshot still there.],
    record: [Snapshots removed and kept.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E4 $RUN
```,
    record: [Verdicts.]),
)
