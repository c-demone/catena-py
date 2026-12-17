#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# Smoke test: check the cluster, then plan and run the example pipeline.
# Run as the catena user inside the test cluster:
#   docker compose exec -u catena slurm bash -l /data/dev/slurm/run-example.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="/opt/catena/bin:$PATH"

catena check --cluster dev
catena plan "$HERE/example/pipeline.yml"
catena run "$HERE/example/pipeline.yml" --wait --poll 2 --run-id "smoke-$(date +%H%M%S)"

latest="$(ls -td ~/lux/smoke-* | head -1)"
echo
echo "report written by the last job:"
cat "$latest/report/report/report.txt"

echo
echo "the sweep, one row per array task:"
python3 -c "import pyarrow.dataset as ds, sys; t = ds.dataset(sys.argv[1]).to_table(); assert t.num_rows == 3, t; print(t.sort_by('task'))" \
    "$latest/sweep/scaled"

echo
catena show "$(basename "$latest")"
