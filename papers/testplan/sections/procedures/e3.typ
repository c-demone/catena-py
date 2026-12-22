// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E3",
  materials: [
    - The Docker test cluster, or the home lab's four-node cluster with `lux_root` on its NFS export.
    - A job image with Python (pyarrow, polars, pandas), R (`arrow`), Julia (`Arrow.jl`, `Parquet2.jl`) and `b3sum`, the same image on every node.
    - 25 GB of free disk on `lux_root`.
  ],
  lab([Open a results folder and record the languages and libraries.],
    cmd: ```sh
RUN=$(catena-bench env --exp E3 --tier nightly)
jq '.languages' $RUN/manifest.json
```,
    see: [A version for Python, pyarrow, polars, pandas, R, arrow, Julia, Arrow.jl and Parquet2.jl.],
    record: [The versions.]),
  lab([Generate the type matrix and the round-trip pipelines.],
    cmd: ```sh
catena-bench gen lux --seed 3 --matrix all --rows 10000 --out /lab/e3
catena plan /lab/e3/roundtrip-sdk.yml
```,
    see: [A DAG from Python through R and Julia to bash and back to Python.],
    record: [Seed, number of columns.]),
  lab([Run the round trip with the SDKs, then with plain Arrow on the `LUX_*` paths.],
    cmd: ```sh
catena run /lab/e3/roundtrip-sdk.yml --cluster lab --wait
catena run /lab/e3/roundtrip-plain.yml --cluster lab --wait
catena lux inspect <lux_root>/<run id>/py_out/matrix
```,
    see: [Both runs complete; `catena lux inspect` shows the schema and row count.],
    record: [The two run ids.]),
  lab([Compare the last table with the first, column by column.],
    cmd: ```sh
catena-bench check E3 --compare <first run id> <second run id> --out $RUN
```,
    see: [A row per column and per language with `same`, or the difference (a type widened, a time zone dropped, a null turned into `NaN`).],
    record: [Every difference, and whether the docs mention it.]),
  lab([Measure sealing: write 1 GB and 10 GB tables through Lux and directly, five times each, interleaved.],
    cmd: ```sh
catena-bench run E3 --step seal-cost --sizes 1G,10G --libs pyarrow,polars,arrow-r \
  --reps 5 --order ABAB --out $RUN
```,
    see: [One line per run with seconds and bytes for `lux` and for `direct`.],
    record: [Median ratio per size and library.]),
  lab([Write one output from a job array of 100 tasks.],
    cmd: ```sh
catena run /lab/e3/array-parts.yml --cluster lab --wait
catena-bench check E3 --parts <run id> --expect 100
```,
    see: [`100 parts, each once`.],
    record: [Parts found, missing or doubled.]),
  lab([Break the contract on purpose: a job that writes an undeclared output, and one that skips a declared one.],
    cmd: ```sh
catena run /lab/e3/contract-errors.yml --cluster lab --wait; echo $?
catena logs latest skips-output --err
```,
    see: [The run fails with a non-zero exit; the log names the missing output.],
    record: [The messages, word for word.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E3 $RUN
```,
    record: [Verdicts.]),
)
