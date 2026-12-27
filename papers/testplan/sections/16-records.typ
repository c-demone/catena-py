// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("ledger", [What each run records])

#lead[A result is only as good as what is known about how it was produced. Every run, at
home or in the cloud, writes the same small set of files.]

```text
results/
  E2/2027-02-03_8c1d2e4_nightly/
    manifest.json      the cluster, software and settings, below
    samples.parquet    one row per measurement, per repetition
    sdiag.jsonl        the scheduler's counters, every minute
    summary.md         medians, p95, ratios to baseline, pass or fail per rule
    notes.md           what was observed that isn't a number
```

```json
{
  "experiment": "E2", "tier": "nightly", "catena_commit": "8c1d2e4",
  "started": "2027-02-03T02:10:44Z", "seed": 2,
  "cluster": {
    "slurm": "25.11", "api_versions": ["0.0.41", "0.0.42", "0.0.43", "0.0.44"],
    "api_used": "0.0.44", "nodes": 64, "simulated": true, "accounting": true,
    "settings": {"MaxJobCount": 20000, "MaxArraySize": 10001,
                 "SchedulerParameters": ""}
  },
  "baselines": {"snakemake": "<version>, slurm plugin <version>",
                "nextflow": "<version>"},
  "machines": [{"role": "home", "cpus": 8, "memory_gb": 32, "kernel": "6.11"}],
  "repetitions": 5, "order": "ABAB", "queue": "empty"
}
```

For a cloud run, `machines` lists each VM with its region, size, spot or on demand, and the
price paid an hour. The values above are placeholders showing the shape. `summary.md` states
each pass rule from the experiment, the measured ratio with its 95% interval, and the
verdict, so a release review can read every experiment's result in a few minutes.

== The record sheet

Each lab procedure says what to write down at each step. On paper, it goes on this sheet; the
harness writes the same values into `summary.md` and `notes.md`, and the sheet is where a
person notes what the numbers don't show. Copy the next page as many times as needed: one
sheet per experiment per run.

#pagebreak()
#let field(label) = box(width: 100%, {
  text(size: 7pt, weight: 800, fill: slate, tracking: 0.08em, upper(label))
  v(12pt)
  line(length: 100%, stroke: 0.5pt + rule)
})
#text(size: 8pt, weight: 800, fill: teal, tracking: 0.2em, [CATENA TEST PLAN · RECORD SHEET])
#v(10pt)
#grid(columns: (1fr, 1fr, 1fr, 1fr), column-gutter: 12pt, row-gutter: 14pt,
  field[Experiment], field[Tier], field[Date], field[Operator],
  field[Commit], grid.cell(colspan: 2, field[Run folder]), field[Seed],
  grid.cell(colspan: 2, field[Cluster, Slurm and API version]), grid.cell(colspan: 2, field[Region or setting]),
)
#v(14pt)
#table(
  columns: (26pt, 1.3fr, 0.9fr, 30pt, 0.8fr, 0.8fr, 0.8fr, 1.6fr),
  rows: (auto,) + (19pt,) * 14,
  stroke: 0.5pt + rule,
  [Step], [Setting], [Tool], [Runs], [Median], [p95], [÷ base], [What you saw],
  ..range(14 * 8).map(_ => []),
)
#v(12pt)
#table(
  columns: (1fr, 70pt, 1.4fr),
  rows: (auto,) + (19pt,) * 4,
  stroke: 0.5pt + rule,
  [Pass rule], [Verdict], [Notes],
  ..range(4 * 3).map(_ => []),
)
#v(12pt)
#grid(columns: (1fr, 1fr), column-gutter: 12pt, field[Signed], field[Checked by])
