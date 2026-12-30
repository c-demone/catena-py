# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for a workflow tool in E4's retry tests: runs the generated pipeline's
jobs on this machine, in order, the way Snakemake writes outputs (out/<job>.txt).

    fake_reuse_tool.py WORK first     every job whose parents have outputs
    fake_reuse_tool.py WORK retry     the same, skipping jobs that have an output
    fake_reuse_tool.py WORK rerun     every job again, outputs or not (a bad retry)
    fake_reuse_tool.py WORK clobber   a retry that also rewrites the first output
"""
import json
import subprocess
import sys
from pathlib import Path

work, mode = Path(sys.argv[1]), sys.argv[2]
info = json.loads((work / 'dag.json').read_text())
failed = False
for j in info['order']:
    out = work / 'out' / f'{j}.txt'
    ins = [work / 'out' / f'{p}.txt' for p in info['parents'][j]]
    if mode in ('retry', 'clobber') and out.exists():
        continue
    if not all(i.exists() for i in ins):
        continue
    p = subprocess.run(['bash', str(work / 'job-e4.sh'), j, str(out), *map(str, ins)])
    failed |= p.returncode != 0
if mode == 'clobber':
    first = work / 'out' / f"{info['order'][0]}.txt"
    first.write_text('not what it was\n')
sys.exit(1 if failed else 0)
