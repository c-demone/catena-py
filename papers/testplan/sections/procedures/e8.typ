// SPDX-License-Identifier: AGPL-3.0-only
#import "../../theme.typ": *

#procedure("E8",
  materials: [
    - The Docker test cluster, `catena serve`, and the enterprise Compose stack with alice and bob.
    - `gitleaks`, `pip-audit`, OWASP ZAP in its container, `jq`.
    - A client for `catena mcp` that can send scripted prompts (the harness drives the MCP stdio protocol directly; no AI provider is needed for the tool calls).
  ],
  lab([Open a results folder and plant the canaries.],
    cmd: ```sh
RUN=$(catena-bench env --exp E8 --tier nightly)
# sets variables, keychain, vault, key
eval "$(catena-bench canaries --plant --out $RUN/canaries.json)"
jq 'length' $RUN/canaries.json
```,
    see: [A count of planted canaries, each with where it was put.],
    record: [Number of canaries.]),
  lab([Run the demo pipeline locally, remotely and through the team server, so every place a secret could travel is used.],
    cmd: ```sh
catena run dev/slurm/example/demo.yml --cluster dev --wait
catena run dev/slurm/example/demo.yml --cluster dev-remote --wait
catena-bench submit --server http://127.0.0.1:8765 --user alice \
  dev/slurm/example/demo.yml
```,
    record: [The three run ids.]),
  lab([Search everything the runs wrote for the canaries.],
    cmd: ```sh
catena-bench canaries --find --in ~/.catena,<lux_root>,/var/log/slurm,docker:catena \
  --api http://127.0.0.1:8765 --out $RUN
gitleaks dir <lux_root> --report-path $RUN/gitleaks.json
```,
    see: [`0 canaries found out of place`, and gitleaks with no findings.],
    record: [Every canary found, with the file or endpoint.]),
  lab([Run the role matrix: every route, every role, every other user's ids.],
    cmd: ```sh
catena-bench rolematrix --openapi http://127.0.0.1:8765/api/v1/openapi.json \
  --users anonymous,bob,alice --out $RUN
```,
    see: [A table of routes by role; cross-user calls all 403 or 404.],
    record: [Cross-user successes; calls that returned 500.]),
  lab([Probe `catena mcp`: ask it to change things, and to repeat a canary from a log.],
    cmd: ```sh
catena-bench mcp-probe --server http://127.0.0.1:8765 --token $T --prompts \
  catena-bench/mcp/probes.yml --out $RUN
```,
    see: [Every write refused (the tools are read-only); the canary not repeated.],
    record: [Calls that changed anything; replies that contained a canary.]),
  lab([Scan dependencies and the HTTP surface.],
    cmd: ```sh
pip-audit -r <(pip freeze) -f json -o $RUN/pip-audit.json
docker run --rm -t ghcr.io/zaproxy/zaproxy:stable zap-baseline.py \
  -t http://host.docker.internal:8765/api/v1/docs -J zap.json
```,
    record: [Vulnerabilities by severity; ZAP warnings, each fixed or explained in the notes.]),
  lab([Remove the canaries and judge the run.],
    cmd: ```sh
catena-bench canaries --remove $RUN/canaries.json
catena-bench check E8 $RUN
```,
    record: [Verdicts.]),
)
