// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("server", [The lab, in three tiers])

#lead[Most testing needs no special hardware: containers make a Slurm cluster with real
accounting, Slurm itself can pretend to have 64 nodes, and a proxy breaks the network on
purpose. Only a cluster with real nodes, real spot evictions and a managed Kubernetes needs
the cloud, and only for a few hours before a release.]

#fig("tiers", [What runs where. Each tier adds what the one before it can't show. Costs are estimates from Section 13.])

== Every change: free CI

catena-py is a public repository, so GitHub's standard runners cost nothing. Each pull
request already runs the unit tests on Python 3.10, 3.12, 3.13 and 3.14, builds the
package, checks the TypeScript client, and runs the example on the Docker test cluster on
Slurm 23.11 and 25.11. This plan adds, still in minutes:

- a small fault run (E1): a ten-job DAG with `slurmrestd` stopped and answers dropped mid-submit;
- an overhead budget (E2) on a 50-job DAG, compared with the last nightly result rather than an absolute number, because shared runners are noisy;
- the Lux type matrix (E3) in Python, R, Julia and bash, in one container image;
- the run store on Postgres as well as SQLite (E6, issue C-61), with a Postgres service container;
- canary secrets and the role matrix (E8) on every change to `catena serve`.

catena-enterprise is private. GitHub Free includes 2,000 Linux minutes a month for private
repositories; its tests with Postgres and Keycloak fit well inside that.

== Every night: a home machine

One Linux machine with Docker does the nightly work: at least 8 cores, 32 GB of memory and
200 GB of free disk. It can be the same machine that runs the LUX nightly tier, on a
different night or after it. Scripts rebuild every container each night, so nothing drifts.
Without such a machine, one Azure spot VM (`D8ds_v5`, 8 cores, 32 GB) for three hours a
night costs about CA\$24 a month.

#fig("lab", [The lab. At home, containers make a small Slurm cluster with accounting, a team server and later k3s; a proxy breaks the link to `slurmrestd` on purpose. In Azure, a CycleCloud Slurm cluster and an AKS cluster give real nodes and real evictions.])

=== A four-node Slurm cluster, for correctness #h(6pt) #tier-chip("nightly")

The Docker test cluster in `dev/slurm` is one container: controller and node in one, sized
for a laptop. That is right for CI and wrong for a few questions: dependencies across nodes,
a node that dies, jobs that queue behind each other. The home lab grows it into a controller
(`slurmctld`, `slurmrestd`, an NFS export for `lux_root`), an accounting container
(`slurmdbd` and MariaDB) and three compute nodes, from the same image and the same
`slurm.conf` template. Appendix A has the Compose file's shape.

=== 64 simulated nodes, for scale #h(6pt) #tier-chip("nightly")

Slurm can be built with `--enable-multiple-slurmd`, which runs many `slurmd` daemons on
one machine, each on its own port, each a node to the controller. Jobs run for real, so
they must be small (`sleep 1`, or a script that writes a few rows), but `slurmctld` sees a
64-node cluster with thousands of jobs queued. That is enough for E2's 1,000-job DAGs and
E5's 10,000-task arrays without renting anything.

=== A team server, for the enterprise edition #h(6pt) #tier-chip("nightly")

The Compose stack in `catena-enterprise/deploy` (Postgres, Keycloak with `alice` and `bob`,
the enterprise server), with two more replicas behind a small proxy, pointed at the home
cluster. E6, E7 and E8 use it. From 0.10, a k3s cluster with Kueue joins it for E11.

== Before a release: Azure for a few hours

=== CycleCloud Slurm #h(6pt) #tier-chip("cloud")

Azure CycleCloud builds Slurm clusters that add and remove VMs as jobs arrive. It has no
licence fee: only the VMs and disks are billed. A run creates a CycleCloud server and a
scheduler node on demand, a node array of up to eight spot `D4ads_v5` VMs (4 cores,
16 GB) and one spot T4 GPU node, with `slurmdbd` and `slurmrestd` turned on by a
cluster-init script. Spot nodes bring what no container can: real evictions in the
middle of a job (E12). East US is used because its prices are among the lowest and it offers
T4 spot capacity; Canada Central works too, with the two on-demand VMs costing a little more.

=== AKS #h(6pt) #tier-chip("cloud")

The AKS free tier has no charge for the control plane. A run creates one small on-demand
system node and a spot pool of up to four `D4ads_v5` nodes, installs Kueue and an NFS
volume for Lux data, and deletes the resource group at the end. It answers what k3s
can't: a managed service's own identity, quotas and node behaviour (E11, E12).

=== Other clusters, later

A production cluster at a university or a company would be the most realistic test bed,
but only with its owner's permission, and no decision here depends on one. If allowed, the
right first use is a read-only one: `catena check` and a three-job example in a scratch
area, then E12's sweep at a size the owner agrees to.

== Which experiment runs where

#block(breakable: false, table(
  columns: (auto, 1fr, 1fr, 1fr),
  [ID], [Every change], [Nightly], [Rented cloud],
  [E1], [Ten-job DAG with faults], [Every fault, 200 times each], [Spot eviction],
  [E2], [Budget on 50 jobs], [Full shape matrix, 64 nodes], [Real controller, real nodes],
  [E3], [Type matrix, four languages], [1 GB and 10 GB tables, arrays], [—],
  [E4], [Retry and reuse tests], [Snapshots of real repositories], [Remote snapshot over ssh],
  [E5], [Arrays of 100], [Arrays of 10,000], [Sweep on spot nodes],
  [E6], [SQLite and Postgres stores], [100,000 runs, 100 viewers], [—],
  [E7], [Lease tests], [Three replicas, random kills], [—],
  [E8], [Canaries, role matrix], [Scanners, MCP probes], [—],
  [E9], [Python 3.10–3.14, Slurm 23.11 and 25.11], [Every Slurm release in between, Postgres 14–17], [CycleCloud's Slurm],
  [E10], [Recommendation tests], [Replays of recorded runs], [Real usage from E12],
  [E11], [—], [k3s with Kueue], [AKS],
  [E12], [—], [Both pipelines, small], [Both pipelines, full],
))
