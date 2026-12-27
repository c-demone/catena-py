// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("coin", [What it costs])

#lead[Everything that runs on each change and each night can cost nothing. The paid part is
a campaign of two short Azure runs before a release, about CA\$7, almost all of it the two
on-demand VMs that run CycleCloud and the Slurm scheduler. The rest of this section shows
the arithmetic, so it can be redone when prices move.]

== Prices used

#table(
  columns: (1.6fr, auto, auto, 1.5fr),
  [Item], [USD], [CAD], [Source, as read on 22 Dec 2026],
  [`D4s_v5` on demand, East US, per hour (CycleCloud, scheduler)], [0.192], [0.28], [devzero.io price tracker for Azure; 0.214 (CA\$0.31) in Canada Central],
  [`D4ads_v5` spot, East US, per hour (compute nodes, AKS spot pool)], [0.043], [0.06], [devzero.io; on demand 0.206 (CA\$0.30)],
  [`D2s_v5` on demand, East US, per hour (AKS system node)], [0.096], [0.14], [devzero.io; system pools can't use spot],
  [`NC4as_T4_v3` spot, East US, per hour (one T4 GPU)], [0.18], [0.26], [devzero.io; on demand 0.526 (CA\$0.76)],
  [`D8ds_v5` spot, Canada Central, per hour (nightly fallback)], [0.169], [0.24], [devzero.io, as read for the LUX test plan on 21 Dec 2026],
  [AKS control plane, free tier], [0], [0], [Azure Kubernetes Service pricing page: you pay only for the nodes and other resources],
  [Azure CycleCloud software], [0], [0], [Microsoft Learn: you pay only for the Azure resources a cluster uses],
  [Data into Azure (downloading public data)], [0], [0], [Azure bandwidth pricing: inbound is free; only results, a few MB, come home],
  [GitHub Actions], [0], [0], [Free on public repositories; GitHub Free includes 2,000 minutes a month for private ones],
)

Exchange rate: 1.4426 CAD per USD, the published daily average rate for 18 December 2026.
devzero.io is a third-party tracker and shows no date on its prices; check each one in the
Azure pricing calculator for East US before the first paid run.

== One cloud campaign

#block(breakable: false)[
Each run adds 10% for OS disks, the storage account CycleCloud needs, public addresses, the
load balancer AKS creates, and rounding.

#table(
  columns: (1.1fr, 2fr, auto, auto),
  [Run], [What is rented], [USD], [CAD],
  [CycleCloud Slurm (E1, E2, E5, E9, E10, E12)], [CycleCloud and scheduler on demand for 6 h (\$2.30); 20 spot node-hours of `D4ads_v5` (\$0.86); 2 h of a spot T4 (\$0.36)], [3.88], [5.59],
  [AKS (E11, E12)], [One `D2s_v5` system node for 4 h (\$0.38); 12 spot node-hours of `D4ads_v5` (\$0.52)], [0.99], [1.43],
  [*Campaign*], [], [*4.87*], [*7.02*],
)
]

If spot capacity isn't available and the nodes fall back to on demand, the campaign rises by
about CA\$9.40, to about CA\$16.40. The two on-demand VMs cost the same either way, so the
biggest saving left is to stop CycleCloud's own VM as soon as the scheduler is up, which a
later version of the run script can try.

== From now to 1.0

#table(
  columns: (1fr, 2fr, auto),
  [Release], [Paid runs], [CAD],
  [0.9], [A shorter CycleCloud run (4 h, 10 node-hours, no GPU) for E2, E10 and E1's eviction], [3.12],
  [0.10], [The AKS run for E11], [1.43],
  [0.11], [The full campaign for E12, C-26's release-candidate bar], [7.02],
  [Allowance], [One repeat of the full campaign, for a failed or evicted run], [7.02],
  [*To 1.0*], [], [*18.59*],
)

== By tier and by month

#table(
  columns: (1fr, 1.2fr, 1.2fr),
  [Tier], [Cheapest], [Otherwise],
  [Every change], [CA\$0: catena-py is public], [CA\$0 for catena-enterprise inside GitHub Free's 2,000 private minutes],
  [Nightly], [CA\$0 on a home machine, shared with the LUX nightly tier], [≈ CA\$24 a month on a spot `D8ds_v5`, 3 h a night],
  [Rented cloud], [≈ CA\$7 per campaign, one per release], [≈ CA\$16 per campaign on demand],
)

#stats(
  ([CA\$0–7], [a typical month, with a campaign in release months]),
  ([≈ CA\$40], [a heavy month: rented nightly VM, on-demand campaign]),
  ([< CA\$20], [every paid run from 0.9 to 1.0]),
)

== Guards against a surprise bill

#cards(columns: 2,
  ("folder", [One resource group per run], [Everything a run rents goes in one group tagged `purpose=catena-test` with an expiry time. The run script deletes the group when it exits, whether it passed, failed or was interrupted.]),
  ("eye", [A sweeper], [A timer at home deletes any catena test group past its expiry, in case a run script dies with its machine. The LUX sweeper can watch both tags.]),
  ("coin", [A budget alert], [An Azure budget of CA\$25 a month, with alerts at half and at 90%, on a personal subscription. If the subscription is shared with the LUX tests, its CA\$75 budget covers both, with this plan's runs tagged apart.]),
  ("bolt", [Spot, autoscale, public data], [Spot VMs with eviction set to delete; CycleCloud removes idle nodes after a few minutes; the pipelines download public data inside Azure, so nothing large is uploaded or downloaded.]),
)

#callout(kind: "note", title: [An eviction is a result here])[
  In the LUX plan a spot eviction voids a speed run. Here, E1 and E12 cause evictions on
  purpose, because a real cluster loses nodes. A timing run (E2, E5) that is evicted
  unplanned is still marked void and run again; it never mixes samples from two machines.
]
