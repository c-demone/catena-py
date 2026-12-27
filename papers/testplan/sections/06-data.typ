// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("table", [Data between languages])

#lead[catena's second promise is that a table written in Python arrives in R, Julia or a
shell script exactly as it left, through Lux's on-disk format, with or without an SDK. One
experiment checks every type a real pipeline uses, then checks what sealing costs.]

#experiment("E3", [Lux hand-off, lossless and cheap], tiers: ("change", "nightly"), when: "0.9",
  question: [Does every common column type survive a trip from Python to R to Julia to bash and back through Lux Local, and does sealing an output cost more than writing the same Parquet file directly?],
  hypothesis: [Every type in the matrix arrives with the same values, nulls and schema, or with a loss the docs name; sealing adds under 5% to writing a 1 GB table, because it writes the same Parquet files and only adds a small manifest.])[
  #part("Setup")[
    - A type matrix from a seed: integers of every width, floats with `NaN` and infinities, nulls in every column, strings with emoji and right-to-left text, dates, timestamps with and without a time zone, decimals, booleans, dictionary-encoded strings, lists and structs, a column of large strings.
    - A pipeline per direction: Python (pyarrow, polars and pandas) writes, R (`arrow`) reads and writes, Julia (`Arrow.jl`, `Parquet2.jl`) reads and writes, bash checks a blob's bytes with `b3sum`, Python reads the last one and compares with the first.
    - Each language tried with the SDK where one exists and with plain Arrow on the `LUX_IN_*` and `LUX_OUT_*` paths, as the README shows for R.
    - Sizes: the matrix at 10,000 rows for correctness; 1 GB and 10 GB tables for cost; a job array of 100 tasks each writing its part of one output.
  ]
  #part("Measure and observe")[
    Columns whose values, null counts or Arrow types differ after the round trip (must be zero
    or documented); time and bytes to seal compared with the same library writing Parquet to
    the same disk; whether the array's output has every part exactly once; what happens when a
    job writes an output it didn't declare, or doesn't write one it did.
  ]
  #part("Baseline")[
    The same library writing Parquet directly to the same folder, and reading it back, with no
    Lux in between. That is what a Snakemake or Nextflow user does, so it is also their cost.
  ]
  #part("Pass rule")[
    #decided Tables are Parquet/Arrow and anything else is a blob; a job's declared outputs are sealed, or the job fails (the Lux v1 contract).
    #proposed Zero undocumented differences in the type matrix; sealing within 5% of a plain Parquet write at 1 GB and 10 GB. The same matrix becomes the conformance suite shared with the LUX repository when Lux Fabric arrives in 0.9.
  ]
]

#include "procedures/e3.typ"
