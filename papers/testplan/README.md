# catena · Test plan and benchmarks

A print-ready test plan for catena, in the same layout as the LUX test plan and in the
Catena Design System's look (Inter, JetBrains Mono, navy and cyan). Twelve experiments,
each with a question, a hypothesis, a pass rule and a step-by-step lab procedure, measured
against `sbatch`, Snakemake and Nextflow, with costs in CAD.

```console
$ pip install typst fonttools
$ python3 build.py            # → dist/catena-test-plan.pdf, print edition (pages in fours)
$ python3 build.py --screen   # → dist/catena-test-plan-screen.pdf, no notes pages
```

| Path | |
| --- | --- |
| `testplan.typ` | section order |
| `theme.typ` | the look: cover, sections, `experiment`, `part`, `procedure`, `lab`, `tier-chip`, notes pages |
| `sections/` | one file per section; E1 to E12 live in sections 05 to 12, their procedures in `sections/procedures/` |
| `figures/make.py` | draws the cover, the four diagrams and the icons, with `figures/kit.py` |
| `fonts/` | Inter and JetBrains Mono (SIL Open Font License, licences alongside) |
| `assets/catena-mark.svg` | the helix mark, copied from `static/` |

Prices were read on 22 December 2026 at 1.4426 CAD per USD (the published daily average
rate for 18 December 2026). Section 13 lists every source; re-check them before a paid run.

The validation checklist (the hands-on list behind the "Human check" issues) stays separate:
it covers what a person looks at and clicks; this plan covers what is measured and broken on
purpose. Section 1 says how the two fit.
