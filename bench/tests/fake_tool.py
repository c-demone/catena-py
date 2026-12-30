# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for a workflow tool: "submits" each job of a stamped pipeline by appending
it to a ledger, the way sbatch would hand it to Slurm. Used by the harness's own tests."""
import json
import sys
import time
from pathlib import Path

work, ledger, delay = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
stop = int(sys.argv[5]) if len(sys.argv) > 5 and sys.argv[4] == '--stop-after' else None
dag = json.loads((work / 'dag.json').read_text())
token = work.name
for i, name in enumerate(dag['order']):
    if stop is not None and i >= stop:
        sys.exit(1)
    time.sleep(delay)
    with open(ledger, 'a') as f:
        f.write(json.dumps({'id': str(time.time_ns()), 'name': name.replace('CBTOKEN', token),
                            'state': 'PENDING', 'submit': time.time()}) + '\n')
