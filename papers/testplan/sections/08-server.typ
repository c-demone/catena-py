// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("shield", [The server])

#lead[`catena serve` is the one backend every client talks to: the CLI, the monitor,
catena-app, the VS Code extension and `catena mcp`. On a team server it runs as several
replicas on Postgres. One experiment loads it until it slows; the other takes replicas away
while it works.]

#experiment("E6", [The API and live streams under load], tiers: ("change", "nightly"), when: "0.9",
  question: [How fast do the runs list, a run's detail and its live stream answer when the store holds 100,000 runs, and 100 people watch at once? Does the store behave the same on SQLite and Postgres?],
  hypothesis: [On Postgres, the runs list and a run's detail answer in under 200 ms at the 95th percentile with 100,000 runs and 100 open streams; on SQLite, a desktop store of 10,000 runs does the same. Every test passes on both stores.])[
  #part("Setup")[
    - A store seeded from a seed with 10,000, 100,000 and 300,000 recorded runs and their events (about 30 events a run), on SQLite and on Postgres.
    - Load from `k6`: a mix of list, detail, graph, events and log calls in the proportions catena-app makes, at 10, 50 and 200 requests a second; 20, 100 and 500 open server-sent event streams on running runs.
    - The full test suite run against Postgres, which is issue C-61: a store change must not break team servers again, as the 0.7.1 `array` column did.
  ]
  #part("Measure and observe")[
    Latency (median and p95) per endpoint; errors and timeouts; server memory and CPU per
    replica; Postgres connections in use; events delivered late or never on the streams; the
    query plans of the slowest calls.
  ]
  #part("Baseline")[
    The same calls against an empty store, as the server's own floor. There is no other tool
    with the same API, so the comparison is catena against itself as the store grows.
  ]
  #part("Pass rule")[
    #proposed p95 under 200 ms for list and detail at 100,000 runs on Postgres; no stream misses an event at 100 streams; the suite green on both stores in CI before 0.9.
  ]
]

#include "procedures/e6.typ"

#experiment("E7", [A team server that loses a replica], tiers: ("change", "nightly"), when: "0.9",
  question: [With three replicas, when the one holding the watcher's lease stops, does another take over, does each finished run still send exactly one webhook, and do log and run streams resume with nothing lost or repeated?],
  hypothesis: [Over 100 runs with a replica stopped at a random moment during each, every run sends exactly one webhook, the lease moves within 3 minutes, and a stream reconnected with `Last-Event-ID` to another replica carries on with no gap and no repeat.])[
  #part("Setup")[
    The enterprise Compose stack with three replicas on one Postgres, pointed at the home
    cluster; a small webhook receiver that records every call; 100 runs of the demo pipeline
    with a `notify:` webhook, started 30 seconds apart. A chaos script stops a random replica
    (`docker stop`, then `docker kill`, half each) once per run and starts it again a minute
    later. Clients follow streams through a proxy that moves them to another replica when
    theirs stops.
  ]
  #part("Measure and observe")[
    Webhook calls per run (exactly one); time from a replica stopping to another holding the
    lease; time from a run finishing to its webhook; events missing or repeated on resumed
    streams; audit log entries for every submit and cancel; anything a user would notice in
    the app, written down.
  ]
  #part("Baseline")[One replica and no failures, for the time from a run ending to its webhook.]
  #part("Pass rule")[
    #decided Exactly one webhook per run, and streams resume with `Last-Event-ID` (0.8).
    #proposed Lease takeover within 3 minutes in 99 of 100 runs; zero lost or repeated stream events; zero missing audit entries.
  ]
]

#include "procedures/e7.typ"
