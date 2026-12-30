# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the harness itself. They need no Slurm: where the harness asks Slurm what
happened, a fake in this file answers from files the fake tools write."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def lab_dir(tmp_path):
    """An experiments folder with a lab, two fake tools and a small experiment."""
    d = tmp_path / 'experiments'
    d.mkdir()
    (d / 'lab.toml').write_text(f'''
[tiers.change]
cluster = "fake"
partition = "debug"
data = "{tmp_path}/data"
work = "{tmp_path}/work"
results = "{tmp_path}/results"
''')
    # `fast` and `slow` "submit" a pipeline by writing one line per job to a ledger the
    # fake Slurm reads; `broken` stops half way.
    (d / 'tools.toml').write_text('''
[fast]
version = "echo fast 1.0"
submit = "python3 {bench_tests}/fake_tool.py {work} {ledger} 0.00"
[slow]
version = "echo slow 2.0"
submit = "python3 {bench_tests}/fake_tool.py {work} {ledger} 0.15"
[broken]
submit = "python3 {bench_tests}/fake_tool.py {work} {ledger} 0.0 --stop-after 2"
[missing]
requires = ["cmd:no-such-command-anywhere"]
submit = "true"
[future]
planned = "catena 0.10 (C-999)"
submit = "true"
[sleeper]
submit = "sleep {nap}"
''')
    (d / 'e01.toml').write_text('''
id = "E1"
title = "A test experiment"
tiers = ["change"]
seed = 7

[[data]]
name = "dags"
gen = "dag"
out = "{data}/e1"
args = { shape = "chain:4,wide:6", job = "true" }

[[steps]]
id = "submit"
title = "Submit"
tools = ["slow", "fast", "missing", "future"]
measure = "accepted"
matrix = { shape = { change = ["chain:4", "wide:6"] } }
vars = { dag = "{data}/e1/{shape_dir}" }
reps = 3
warmup = 1
timeout = 30

[[steps]]
id = "nap"
title = "Wall time"
tools = ["sleeper"]
vars = { nap = "0.05" }
reps = { change = 2, nightly = 5 }
warmup = 0

[[steps]]
id = "elsewhere"
title = "Only at night"
tools = ["fast"]
tiers = ["nightly"]

[[rules]]
id = "E1.1"
text = "fast within 25% of slow"
kind = "ratio"
step = "submit"
metric = "accepted_s"
subject = "fast"
against = "slow"
bar = 1.25

[[rules]]
id = "E1.2"
text = "no duplicates"
kind = "zero"
step = "submit"
metric = "duplicates"
subject = "fast"

[[rules]]
id = "E1.3"
text = "the future tool is waited for"
kind = "max"
step = "submit"
metric = "accepted_s"
subject = "future"
bar = 1

[[rules]]
id = "E1.4"
text = "nightly only"
kind = "max"
step = "elsewhere"
metric = "accepted_s"
subject = "fast"
bar = 1
''')
    return d


@pytest.fixture
def fake_slurm(monkeypatch, tmp_path):
    """Replace the harness's Slurm queries with a ledger file the fake tools append to:
    one JSON line per "submitted" job."""
    from catena_bench import runner, slurm
    ledger = tmp_path / 'ledger.jsonl'
    ledger.write_text('')

    def jobs_since(start, who=None):
        out = []
        for line in ledger.read_text().splitlines():
            j = json.loads(line)
            # exact times: the real jobs_since rounds to sacct's whole seconds, and the
            # runner sleeps to the next second for it, which the tests skip
            if j['submit'] >= start:
                out.append(j)
        return out

    monkeypatch.setattr(slurm, 'jobs_since', jobs_since)
    monkeypatch.setattr(slurm, 'cancel', lambda ids: None)
    monkeypatch.setattr(slurm, 'wait_empty', lambda who=None, timeout=0: True)
    monkeypatch.setattr(slurm, 'sdiag', lambda: None)
    monkeypatch.setattr(slurm, 'have', lambda cmd: False)
    monkeypatch.setattr(runner, '_next_second', lambda: None)
    return ledger
