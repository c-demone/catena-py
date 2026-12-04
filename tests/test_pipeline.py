# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""End to end: manifest -> SlurmJobs -> FakeSlurm runs scripts -> Lux data."""
import json

import pyarrow.dataset as ds

from catena import Manifest

from conftest import write_manifest

PIPELINE = """
jobs:
  - clean:
      job_script: clean.py
      outputs: {rates: {kind: table}}
  - report:
      job_script: report.sh
      inputs: {rates: clean.rates}
      outputs: {summary: {kind: blob}}
"""


def scripts(tmp_path, report_exit=0):
    (tmp_path / 'clean.py').write_text(
        "import pyarrow as pa\nimport lux\n"
        "lux.put_table('rates', pa.table({'v': list(range(10))}))\n")
    (tmp_path / 'report.sh').write_text(
        '#!/bin/bash\nmkdir -p "$LUX_OUT_SUMMARY"\n'
        'ls "$LUX_IN_RATES" > "$LUX_OUT_SUMMARY/listing.txt"\n'
        f'exit {report_exit}\n')


def test_pipeline_runs_in_order_and_passes_data(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE + """
  - audit:
      job_script: report.sh
      dependencies: {afterany: report}
      outputs: {summary: {}}
""")
    manifest = Manifest(str(path), _submit=False, run_id='run1').open()
    manifest.submit()

    results = manifest.jobs.wait(poll_time=0)
    assert results == {'clean': 'COMPLETED', 'report': 'COMPLETED', 'audit': 'COMPLETED'}, \
        {j['name']: j.get('stderr') for j in fake_cluster.jobs.values()}

    run_dir = tmp_path / 'lux' / 'run1'
    assert ds.dataset(str(run_dir / 'clean' / 'rates'), format='parquet').count_rows() == 10
    listing = (run_dir / 'report' / 'summary' / 'listing.txt').read_text()
    assert '_lux.json' in listing and 'part-0.parquet' in listing
    assert json.loads((run_dir / 'report' / 'summary' / '_lux.json').read_text())['kind'] == 'blob'

    deps = [r['job'].get('dependency') for r in fake_cluster.requests]
    assert deps == [None, 'afterok:100', 'afterany:101']

    record = manifest.run.record
    assert [j['jobid'] for j in record['jobs']] == ['100', '101', '102']
    assert record['jobs'][1]['depends_on'] == {'afterok': ['clean']}
    assert record['profile'].startswith('test@')
    # jobs.wait() recorded every state change in the store
    changes = [e for e in manifest.run.events() if e['kind'] == 'state_changed']
    assert {e['job'] for e in changes} == {'clean', 'report', 'audit'}


def test_failed_parent_skips_children(fake_cluster, tmp_path):
    scripts(tmp_path)
    (tmp_path / 'clean.py').write_text("raise SystemExit(1)\n")
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    manifest = Manifest(str(path), _submit=False).open()
    manifest.submit()
    results = manifest.jobs.wait(poll_time=0)
    assert results == {'clean': 'FAILED', 'report': 'SKIPPED'}
    assert fake_cluster.jobs[101]['state'] == 'CANCELLED'


def test_open_submits_by_default(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    manifest = Manifest(str(path)).open()
    assert manifest.submitted and len(fake_cluster.requests) == 2


def test_logs_default_to_run_folder_and_manifest_options_win(fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, """
jobs:
  - clean:
      job_script: clean.py
      outputs: {rates: {kind: table}}
  - report:
      job_script: report.sh
      inputs: {rates: clean.rates}
      outputs: {summary: {kind: blob}}
      job: {standard_out: /tmp/mine.out, memory_per_node: 1G}
""")
    Manifest(str(path), _submit=False, run_id='run2').open().submit()
    clean, report = (r['job'] for r in fake_cluster.requests)
    log_dir = tmp_path / 'lux' / 'run2' / '_catena' / 'logs'
    assert log_dir.is_dir()
    assert clean['standard_output'] == str(log_dir / 'clean-%j.out')
    assert clean['standard_error'] == str(log_dir / 'clean-%j.err')
    assert report['standard_output'] == '/tmp/mine.out'
    assert report['memory_per_node']['number'] == 1024
    # model defaults are not sent: only what the manifest set
    assert 'mail_type' not in clean and 'memory_per_node' not in clean


def test_python_script_with_arguments_runs(fake_cluster, tmp_path):
    """job_script_args used to put a shell line under a python shebang (v0.1-v0.5)."""
    (tmp_path / 'args.py').write_text("import sys\nprint('args:', sys.argv[1:])\n")
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - a:\n      job_script: args.py\n"
                          "      job_script_args: ['12', \"it's\", 'a b']\n")
    m = Manifest(str(path), _submit=False, run_id='args1').open()
    m.submit()
    rec = fake_cluster.jobs[100]
    assert rec['state'] == 'COMPLETED', rec.get('stderr')
    assert "args: ['12', \"it's\", 'a b']" in rec['stdout']
