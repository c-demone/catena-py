// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("terminal", [Setup recipes])

#lead[The commands behind the lab, as starting points for `catena-bench`'s scripts. Package
names and command-line flags change between releases, so each script should check them
against the version it installs.]

== A four-node Slurm cluster at home

The same image as `dev/slurm`, started five times with different roles. The controller
exports `lux_root` and `/home` over NFS; every container shares one `munge` key and one
`slurm.conf`.

```yaml
# lab/slurm4/compose.yml (shape only)
services:
  controller:
    build: ../../dev/slurm
    hostname: controller
    environment: {ROLE: controller}
    ports: ["127.0.0.1:6820:6820", "127.0.0.1:2222:22"]
  accounting:
    build: ../../dev/slurm
    hostname: accounting
    environment: {ROLE: slurmdbd}
  node1: {build: ../../dev/slurm, hostname: node1, environment: {ROLE: slurmd}}
  node2: {build: ../../dev/slurm, hostname: node2, environment: {ROLE: slurmd}}
  node3: {build: ../../dev/slurm, hostname: node3, environment: {ROLE: slurmd}}
```

```text
# slurm.conf, the lines that differ from dev/slurm
SlurmctldHost=controller
AccountingStorageHost=accounting
NodeName=node[1-3] CPUs=2 RealMemory=3072 State=UNKNOWN
PartitionName=debug Nodes=node[1-3] Default=YES MaxTime=INFINITE State=UP
```

`dev/slurm`'s entrypoint starts every daemon in one container today; a `ROLE` variable that
starts only one is the change this needs.

== 64 simulated nodes

```sh
# build Slurm with several slurmd daemons per machine
./configure --enable-multiple-slurmd --prefix=/opt/slurm
make -j && sudo make install

# slurm.conf: 64 nodes on one host, each slurmd on its own port
NodeName=sim[001-064] NodeHostname=controller Port=17001-17064 CPUs=4 RealMemory=4000
# (a port range per node line; check the Port entry of slurm.conf(5) for your release)
PartitionName=sim Nodes=sim[001-064] Default=YES MaxTime=INFINITE State=UP
MaxJobCount=20000
MaxArraySize=10001

# start one slurmd per node name
for n in $(seq -w 1 64); do sudo /opt/slurm/sbin/slurmd -N sim0$n; done
```

== Breaking the link on purpose

```sh
toxiproxy-server &
toxiproxy-cli create -l 0.0.0.0:16820 -u controller:6820 slurmrestd
# half a second each way
toxiproxy-cli toxic add -n slow -t latency -a latency=500 slurmrestd
# lose every answer
toxiproxy-cli toxic add -n cut -t limit_data -a bytes=0 --downstream slurmrestd
toxiproxy-cli toxic remove -n cut slurmrestd
```

A cluster profile for the proxy is the normal one with `api_port: '16820'`.

== The baselines

```sh
pip install snakemake snakemake-executor-plugin-slurm
snakemake --executor slurm --jobs 1000 --default-resources slurm_partition=debug

curl -s https://get.nextflow.io | bash        # needs Java 17 or later
./nextflow run main.nf -process.executor slurm -process.queue debug
```

== k3s with Kueue, at home

```sh
curl -sfL https://get.k3s.io | sh -
kubectl apply --server-side -f \
  https://github.com/kubernetes-sigs/kueue/releases/download/<version>/manifests.yaml
# a ClusterQueue with 8 CPUs and a LocalQueue
kubectl apply -f lab/k3s/queues.yaml
helm install nfs nfs-ganesha-server-and-external-provisioner/nfs-server-provisioner
```

== A CycleCloud run that cleans up after itself

```sh
RUN=$(date -u +%Y%m%d-%H%M); RG=catena-test-$RUN
az group create -n $RG -l eastus \
  --tags expires=$(date -u -d '+8 hours' +%FT%TZ) purpose=catena-test
trap 'az group delete -n $RG --yes --no-wait' EXIT       # always delete, pass or fail

# once, yours to accept
az vm image terms accept --urn \
  azurecyclecloud:azure-cyclecloud:cyclecloud8-gen2:latest
az vm create -g $RG -n cyclecloud \
  --image azurecyclecloud:azure-cyclecloud:cyclecloud8-gen2:latest \
  --size Standard_D4s_v5 --assign-identity
# then, on that VM: cyclecloud initialize; import the Slurm template with
#   scheduler Standard_D4s_v5,
#   HPC array Standard_D4ads_v5 (Interruptible, MaxCount 8),
#   GPU array Standard_NC4as_T4_v3 (Interruptible, MaxCount 1),
#   and a cluster-init script that enables slurmdbd and slurmrestd with JWT
# check every flag with `az vm create --help` and the CycleCloud Slurm docs
```

Accepting the CycleCloud image's marketplace terms is a step for the subscription's owner
to take, once, in the portal or with the command above.

== An AKS run that cleans up after itself

```sh
az aks create -g $RG -n catena-aks --tier free \
  --node-count 1 --node-vm-size Standard_D2s_v5 \
  --enable-oidc-issuer --generate-ssh-keys
az aks nodepool add -g $RG --cluster-name catena-aks -n spot --priority Spot \
  --eviction-policy Delete --spot-max-price -1 --node-vm-size Standard_D4ads_v5 \
  --enable-cluster-autoscaler --min-count 0 --max-count 4
az aks get-credentials -g $RG -n catena-aks
# then Kueue and the NFS provisioner as at home
```

== The sweeper and the budget

```sh
# cron at home, every hour: delete any test group past its expiry
now=$(date -u +%FT%TZ)
az group list --query "[?tags.purpose=='catena-test'].[name, tags.expires]" -o tsv |
while read name expires; do
  [[ "$expires" < "$now" ]] && az group delete -n "$name" --yes --no-wait
done

# once: a monthly budget of 25 in the subscription's currency;
# add alerts at 50% and 90% in the portal
az consumption budget create --budget-name catena-tests --amount 25 --category cost \
  --time-grain monthly --start-date 2027-01-01 --end-date 2027-12-31
```
