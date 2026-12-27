// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E7",
  materials: [
    - catena-enterprise's `deploy` Compose stack (Postgres, Keycloak, the server) with `CATENA_CLUSTERS=store`, with two more replicas on ports 8766 and 8767, as in the validation checklist's 0.8 section, behind the harness's small proxy.
    - The home cluster, an operator token in `CATENA_TOKEN_DEV`, and the `tok` helper from the validation checklist for alice's token.
    - The harness's webhook receiver on port 9000.
  ],
  lab([Open a results folder and start three replicas.],
    cmd: ```sh
RUN=$(catena-bench env --exp E7 --tier nightly)
cd catena-enterprise/deploy && docker compose up -d --build
for n in 2 3; do docker compose run -d --name catena$n -p \
  127.0.0.1:876$((n+4)):8765 catena; done
docker ps --format '{{.Names}} {{.Status}}' | grep catena
```,
    see: [Three catena containers `Up`, beside Postgres and Keycloak.],
    record: [Image versions.]),
  lab([Check all three see the same clusters, and find which holds the watcher's lease.],
    cmd: ```sh
for p in 8765 8766 8767; do curl -s -H "Authorization: Bearer $(tok alice)" \
  localhost:$p/api/v1/clusters | jq -c '[.[].name]'; done
catena-bench lease --store postgresql://catena:catena@127.0.0.1/catena
```,
    see: [The same list three times; one replica named as the lease holder.],
    record: [The lease holder.]),
  lab([Measure the baseline: 20 runs with one replica and no failures.],
    cmd: ```sh
catena-bench run E7 --step baseline --replicas 1 --runs 20 --webhook \
  http://host.docker.internal:9000 --out $RUN
```,
    record: [Median seconds from a run ending to its webhook.]),
  lab([Run 100 runs, stopping a random replica once during each.],
    cmd: ```sh
catena-bench run E7 --step chaos --replicas 3 --runs 100 \
  --stop random --restart-after 60 \
  --webhook http://host.docker.internal:9000 --out $RUN
```,
    see: [A line per run: replica stopped, new lease holder and when, webhook calls received.],
    record: [Runs with zero or two webhooks (should be none); longest takeover.]),
  lab([Follow a log stream through the proxy while its replica stops, and check the events.],
    cmd: ```sh
catena-bench run E7 --step resume --streams 20 --out $RUN
```,
    see: [Each stream reconnects with `Last-Event-ID` to another replica; `0 missing, 0 repeated`.],
    record: [Missing and repeated events.]),
  lab([Check the audit log has every submit and cancel the harness made.],
    cmd: ```sh
curl -s -H "Authorization: Bearer $(tok alice)" \
  "localhost:8765/api/v1/audit?action=runs&format=jsonl" \
  > $RUN/audit.jsonl
catena-bench check E7 --audit $RUN/audit.jsonl
```,
    record: [Entries expected and found.]),
  lab([Judge the run, and stop the stack.],
    cmd: ```sh
catena-bench check E7 $RUN
docker compose down
```,
    record: [Verdicts.]),
)
