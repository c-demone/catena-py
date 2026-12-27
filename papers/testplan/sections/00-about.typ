// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#page(header: none, footer: none, {
  v(1fr)
  text(size: 8pt, weight: 800, fill: teal, tracking: 0.2em, [ABOUT THIS PLAN])
  v(8pt)
  text(size: 18pt, weight: 800, fill: ink, tracking: -0.01em, [How catena will be tested, what each test must show, and what it costs])
  v(12pt)
  block(width: 400pt, [
    catena makes promises: a pipeline is submitted once and only once, data handed from
    Python to R arrives exactly as it left, a retry reuses what finished, a team server
    survives losing a replica, nobody sees another user's runs. This plan turns each
    promise into an experiment that could fail, measured against the tools people use
    today, on hardware one person can afford.

    It follows catena 0.8.0 (tagged 19 December 2026) and its roadmap to 1.0. Nothing here
    has been run yet, and no money has been spent. Numbers in pass rules are proposals
    until the first baselines exist. The hands-on validation checklist, where every
    release's screens and commands are looked at by a person, stays separate; Section 1
    says how the two fit.
  ])
  v(16pt)
  text(size: 8pt, weight: 800, fill: slate, tracking: 0.12em, [HOW TO READ THE MARKS])
  v(8pt)
  table(
    columns: (auto, 1fr), stroke: none, inset: (x: 0pt, y: 5pt), column-gutter: 10pt,
    table.header([], []),
    tier-chip("change"), [Runs on every pull request, on free CI runners. Minutes, not hours.],
    tier-chip("nightly"), [Runs every night on a home machine (or one rented spot VM), rebuilt from scripts.],
    tier-chip("cloud"), [Runs before a release on rented Azure resources, deleted when the run ends.],
    release("0.9"), [The release whose bar the experiment decides.],
    decided, [A bar already set by the roadmap or the docs, such as "exactly one webhook per run".],
    proposed, [A number this plan suggests, to be confirmed from the baselines.],
  )
  v(16pt)
  text(size: 8pt, fill: slate, [
    Prices were read on 22 December 2026 and converted at 1.4426 CAD per USD, the
    published daily average rate for 18 December 2026 that the LUX test plan also uses.
    Section 13 names every source. Cloud prices change, and spot prices change daily, so
    re-check them before each paid run.
  ])
  v(1fr)
})
