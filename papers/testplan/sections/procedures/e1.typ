// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E1",
  materials: [
    - The home lab's four-node Slurm cluster (Appendix A) with accounting, or for the CI version the Docker test cluster in `dev/slurm`.
    - catena at the commit under test, Snakemake with its Slurm plugin, `toxiproxy`, `jq`.
    - A cluster profile `lab-faulty` whose `api_port` is the proxy's (16820), and a token from `scontrol token`.
    - A blank record sheet (Appendix B), headed "E1".
  ],
  lab([Open a results folder and record the cluster.],
    cmd: ```sh
# creates the folder, writes manifest.json
RUN=$(catena-bench env --exp E1 --tier nightly)
jq '.cluster' $RUN/manifest.json
```,
    see: [Slurm version, API versions served, four nodes, the catena commit; no empty fields.],
    record: [Run folder, commit, date and your name in the sheet header.]),
  lab([Check the cluster answers, directly and through the proxy.],
    cmd: ```sh
toxiproxy-server >/dev/null 2>&1 &
toxiproxy-cli create -l 0.0.0.0:16820 -u controller:6820 slurmrestd
catena check --cluster lab && catena check --cluster lab-faulty
```,
    see: [Both checks end with every step marked ok.],
    record: [The API version each check reports.]),
  lab([Generate the 100-job DAG and run it once with no faults.],
    cmd: ```sh
catena-bench gen dag --seed 1 --shape layers:10x10 --out /lab/e1
catena run /lab/e1/catena.yml --cluster lab-faulty --wait --poll 2
```,
    see: [`all 100 jobs completed`.],
    record: [Wall time of the clean run.]),
  lab([Kill catena at random moments during submission, 200 times.],
    cmd: ```sh
catena-bench run E1 --step kill-client --reps 200 --out $RUN
```,
    see: [For each repetition, the harness kills `catena run`, then runs `catena retry` on what is left and counts jobs in `sacct`.],
    record: [Duplicates, orphans, retries that failed.]),
  lab([Lose the answer: let the submit request reach `slurmrestd`, then cut the connection before the reply.],
    cmd: ```sh
toxiproxy-cli toxic add -n cut -t limit_data -a bytes=0 --downstream slurmrestd
# the harness toggles the toxic
catena-bench run E1 --step lost-answer --reps 200 --out $RUN
toxiproxy-cli toxic remove -n cut slurmrestd
```,
    see: [catena reporting a failed request for some jobs. Look in `sacct` for the same job name twice.],
    record: [Duplicates (the number that matters most), and the message catena printed.]),
  lab([Stop `slurmrestd` for 30 seconds, restart `slurmctld`, and expire the token, 200 times each.],
    cmd: ```sh
catena-bench run E1 --step restd-down,ctld-restart,token-expiry --reps 200 --out $RUN
```,
    see: [Runs that pause and continue, or stop with a message naming the cause.],
    record: [For each fault: duplicates, orphans, runs that recovered alone, runs that needed a retry.]),
  lab([Run the same faults against the `sbatch` script and Snakemake.],
    cmd: ```sh
catena-bench run E1 --tools sbatch,snakemake --step kill-client,lost-answer --reps \
  50 --out $RUN
```,
    record: [Duplicates and half-finished pipelines per tool.]),
  lab([Cloud only: on the CycleCloud cluster, start the DAG with five-minute jobs and evict a spot node while a job runs on it.],
    cmd: ```sh
# az vmss simulate-eviction for a scale set
az vm simulate-eviction -g $RG -n <node VM name>
catena status latest --watch
```,
    see: [The job ends as `NODE_FAIL` or is requeued by Slurm; `catena status` agrees with `sacct`.],
    record: [What Slurm did, what catena showed, whether `catena retry` finished the run.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E1 $RUN
```,
    see: [A table of faults by tool with duplicates, orphans and recoveries, and a verdict per pass rule.],
    record: [Verdicts. Write any error message that didn't name its cause in the notes.]),
)
