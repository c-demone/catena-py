// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E9",
  materials: [
    - The Docker test cluster's image, which builds any Slurm release from its tag (`SLURM_TAG`) on a base image (`SLURM_BASE`).
    - Python 3.10 to 3.14, Postgres 14 to 17 in containers, Apptainer and SingularityCE.
    - The latest catena release's four sidecars and their `SHA256SUMS.txt`.
  ],
  lab([Open a results folder.],
    cmd: ```sh
RUN=$(catena-bench env --exp E9 --tier nightly)
```,
    record: [Run folder, commit.]),
  lab([Build the test cluster at each Slurm release, then check which API versions each serves.],
    cmd: ```sh
for tag in 23.11 24.05 24.11 25.05 25.11; do
  SLURM_TAG=$tag catena-bench slurm-image --base auto >> $RUN/images.txt
done
catena-bench run E9 --step check --slurm 23.11,24.05,24.11,25.05,25.11 --out $RUN
```,
    see: [For each release, `catena check` listing the served API versions and suggesting one.],
    record: [Served and suggested API versions per release.]),
  lab([Run the example and the demo on every release and every API version it serves, with and without accounting.],
    cmd: ```sh
catena-bench run E9 --step pipelines --slurm all --api all --accounting 1,0 --out $RUN
```,
    see: [A grid of cells, each `ok` or the first error.],
    record: [Cells that failed, and the field or message.]),
  lab([Run the test suite on each Python, and on each Postgres.],
    cmd: ```sh
catena-bench run E9 --step pytest --python 3.10,3.11,3.12,3.13,3.14 --out $RUN
catena-bench run E9 --step pytest --store \
  postgres:14,postgres:15,postgres:16,postgres:17 --out $RUN
```,
    record: [Pass counts; any skip.]),
  lab([Run a container job with Apptainer and with SingularityCE.],
    cmd: ```sh
catena-bench run E9 --step containers --runtimes apptainer,singularity --out $RUN
```,
    record: [Result per runtime.]),
  lab([On each operating system, check the sidecar's checksum and start it as catena-app does.],
    cmd: ```sh
shasum -a 256 -c SHA256SUMS.txt --ignore-missing
./catena/catena serve --port 0 --ready-json
```,
    see: [`OK` for the download; one JSON line with `url`, `token` and `version`.],
    record: [Seconds to the ready line, per platform.]),
  lab([Cloud only: run the example on CycleCloud's Slurm.],
    cmd: ```sh
catena check --cluster cyclecloud && catena run dev/slurm/example/pipeline.yml \
  --cluster cyclecloud --wait
```,
    record: [CycleCloud's Slurm version, API version used, result.]),
  lab([Judge the run and write the support table.],
    cmd: ```sh
catena-bench check E9 $RUN --support-table > $RUN/support.md
```,
    record: [Verdicts; attach `support.md` to the release.]),
)
