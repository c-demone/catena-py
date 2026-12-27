// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E6",
  materials: [
    - The home machine with Docker; Postgres in a container; `k6`; catena with the `serve` extra.
    - 20 GB of free disk for the seeded stores.
    - The CI version: a Postgres service container in the `pytest` job.
  ],
  lab([Open a results folder.],
    cmd: ```sh
RUN=$(catena-bench env --exp E6 --tier nightly)
```,
    record: [Run folder, Postgres version.]),
  lab([Run the whole test suite against Postgres, the way CI will (C-61).],
    cmd: ```sh
docker run -d --name pg -e POSTGRES_PASSWORD=catena -p 5432:5432 postgres:17
CATENA_STORE=postgresql://postgres:catena@127.0.0.1/postgres pytest -q
```,
    see: [The same pass count as on SQLite, and no skips.],
    record: [Passed, failed, skipped.]),
  lab([Seed both stores at three sizes.],
    cmd: ```sh
catena-bench seed-store --seed 6 --runs 10000,100000,300000 --events 30 \
  --stores sqlite:$RUN/store.db,postgresql://postgres:catena@127.0.0.1/postgres
```,
    see: [Row counts for runs and events per store and size.],
    record: [Seeding time and store size on disk.]),
  lab([Start `catena serve` on each store in turn and measure its floor, with nothing seeded.],
    cmd: ```sh
CATENA_STORE=<store> catena serve --port 8765 --token bench &
k6 run -e A=http://127.0.0.1:8765 -e T=bench catena-bench/k6/app-mix.js --vus 10 \
  --duration 2m
```,
    see: [k6's summary with `http_req_duration` percentiles.],
    record: [p50 and p95 per endpoint, empty store.]),
  lab([Load each seeded store at three request rates, five times each.],
    cmd: ```sh
catena-bench run E6 --step api --stores sqlite,postgres --sizes 10k,100k,300k \
  --rates 10,50,200 --reps 5 --out $RUN
```,
    record: [p95 per endpoint, errors, server memory.]),
  lab([Open 20, 100 and 500 streams on running runs and check every event arrives.],
    cmd: ```sh
catena-bench run E6 --step streams --streams 20,100,500 --minutes 10 --out $RUN
```,
    see: [Per stream: events expected, received, late (over 5 seconds).],
    record: [Missed and late events per setting.]),
  lab([Capture the plans of the three slowest calls.],
    cmd: ```sh
catena-bench slowest --store postgres --top 3 --explain > $RUN/plans.txt
```,
    record: [The calls, and any missing index the plans show.]),
  lab([Judge the run.],
    cmd: ```sh
catena-bench check E6 $RUN
```,
    record: [Verdicts.]),
)
