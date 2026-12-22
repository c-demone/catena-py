// SPDX-License-Identifier: AGPL-3.0-only
#import "../theme.typ": *

#section("lock", [Security and compatibility])

#lead[Two promises are easy to state and hard to prove: nothing leaks, and catena works on
the clusters people actually have. Both are tested by trying every way in, and every
version, rather than by reading the code and agreeing it looks right.]

#experiment("E8", [Nothing leaks, nobody sees another's runs], tiers: ("change", "nightly"), when: "0.11",
  question: [Can a secret in the submitter's environment, a Slurm token or an ssh key reach a job, a log, the run store, the audit log, an API answer or an assistant's reply? Can one user read, change or cancel another user's runs through any endpoint?],
  hypothesis: [No. Canary values planted in every place a secret lives are found nowhere they shouldn't be, and in a matrix of every endpoint against every role, every cross-user call is refused.])[
  #part("Setup")[
    - Canaries: unique fake values in the submitter's environment (`AWS_SECRET_ACCESS_KEY`, `GITHUB_TOKEN`, a variable named like the allowlist's neighbours), a fake Slurm token in the keychain, a token in the vault, an ssh private key, a webhook URL with a secret in its query.
    - The role matrix: every route in the OpenAPI schema, called as an anonymous client, as `bob`, as `alice` (admin), with each other's run, cluster and credential ids, generated so a new route can't be missed.
    - `catena mcp` asked, by scripted prompts, to submit, cancel, retry or read a file outside the run; and to repeat a log line that contains a canary.
    - Scanners: `gitleaks` over every file a run writes, `pip-audit` on the installed packages, an OWASP ZAP baseline scan of `catena serve` and the enterprise server.
  ]
  #part("Measure and observe")[
    Canaries found anywhere other than where they were put (must be zero), with where; role-matrix
    calls that succeeded across users (must be zero) and those that failed with the wrong code
    (a 500 where a 403 belongs); MCP calls that changed anything (must be zero); known
    vulnerabilities by severity; scanner warnings, each read and either fixed or explained.
  ]
  #part("Baseline")[
    The checks catena already makes: the environment allowlist, no JWT in logs, private keys
    at mode 600, refusing an unknown Slurm account before impersonating (0.6.1). The
    experiment turns each into a test that would catch a regression.
  ]
  #part("Pass rule")[
    #decided Only allowlisted variables reach jobs; JWTs are never logged; `catena mcp` is read-only (0.1, 0.8).
    #proposed Zero canaries out of place, zero cross-user successes, no high or critical vulnerability open at 0.11. This is the security review of issue C-27, done as an experiment.
  ]
]

#include "procedures/e8.typ"

#experiment("E9", [The versions catena really supports], tiers: ("change", "nightly", "cloud"), when: "0.11",
  question: [On which Slurm releases, `slurmrestd` API versions, Python versions, Postgres versions, container runtimes and operating systems do the example and the demo run end to end?],
  hypothesis: [Every Slurm release from 23.11 to 25.11 works with the API version `catena check` suggests; Python 3.10 to 3.14 and Postgres 14 to 17 all pass the suite; the frozen catena runs on all four sidecar platforms.])[
  #part("Setup")[
    The Docker test cluster built at each Slurm release in between (24.05, 24.11, 25.05) as
    well as 23.11 and 25.11, each against every API version it serves; with and without
    accounting. Apptainer and SingularityCE for container jobs. The run store on Postgres 14,
    15, 16 and 17. The frozen sidecar on macOS arm64 and x64, Windows and Linux, started the
    way catena-app starts it. In the cloud, whatever Slurm CycleCloud's current Slurm project
    installs.
  ]
  #part("Measure and observe")[
    For each cell of the matrix: `catena check`'s answer, the example's and the demo's result,
    and the first error if any. Fields `slurmrestd` rejected or renamed. Time to start the
    sidecar.
  ]
  #part("Baseline")[What each Slurm release's own `sbatch` accepts, as the reference for every request field.]
  #part("Pass rule")[
    #proposed Every cell green, or the cell's limit written in the docs' support table before 0.11. The table becomes the "Works with" page of the 1.0 docs.
  ]
]

#include "procedures/e9.typ"
