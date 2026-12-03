# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from catena.lib.lux import parse_ref, task_env, wrap_script, new_run_id


def test_parse_ref():
    assert parse_ref('clean.rates') == ('clean', 'rates')
    assert parse_ref('a.b.c') == ('a', 'b.c')
    for bad in ('clean', '.x', 'x.'):
        with pytest.raises(ValueError):
            parse_ref(bad)


def test_task_env_paths():
    env = task_env('/lux', 'r1', 'model', {'rates': 'clean.rates'}, {'fit': {}})
    assert env == {
        'LUX_ROOT': '/lux', 'LUX_RUN': 'r1', 'LUX_TASK': 'model',
        'LUX_IN_RATES': '/lux/r1/clean/rates',
        'LUX_OUT_FIT': '/lux/r1/model/fit',
    }


def test_run_ids_are_unique_and_sortable():
    a, b = new_run_id(), new_run_id()
    assert a != b and len(a) == len(b)


def test_no_outputs_means_no_wrapper():
    assert wrap_script('#!/bin/bash\necho hi\n', 't', None) == '#!/bin/bash\necho hi\n'


def run_wrapped(tmp_path, inner: str, outputs: dict):
    script = wrap_script(inner, 'task', outputs)
    path = tmp_path / 'driver.sh'
    path.write_text(script)
    path.chmod(0o755)
    env = {'PATH': f"{Path(sys.executable).parent}:{os.environ['PATH']}",
           'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')}
    for name in outputs:
        env[f'LUX_OUT_{name.upper()}'] = str(tmp_path / 'out' / name)
    return subprocess.run([str(path)], env=env, capture_output=True, text=True)


def test_wrapper_seals_unsealed_outputs(tmp_path):
    inner = '#!/bin/bash\nmkdir -p "$LUX_OUT_SUMMARY"\necho done > "$LUX_OUT_SUMMARY/r.txt"\n'
    proc = run_wrapped(tmp_path, inner, {'summary': {}})
    assert proc.returncode == 0, proc.stderr
    meta = json.loads((tmp_path / 'out' / 'summary' / '_lux.json').read_text())
    assert meta['kind'] == 'blob' and meta['files'][0]['path'] == 'r.txt'


def test_wrapper_runs_any_shebang_and_keeps_sdk_seal(tmp_path):
    inner = ('#!/usr/bin/env python3\n'
             'import lux\n'
             'with lux.blob_dir("m") as d:\n'
             '    (d / "w").write_text("1")\n')
    proc = run_wrapped(tmp_path, inner, {'m': {}})
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / 'out' / 'm' / '_lux.json').is_file()


def test_missing_output_fails_the_job(tmp_path):
    proc = run_wrapped(tmp_path, '#!/bin/bash\ntrue\n', {'fit': {}})
    assert proc.returncode == 3
    assert "output 'fit' was declared but never written" in proc.stderr


def test_script_failure_propagates_and_skips_sealing(tmp_path):
    inner = '#!/bin/bash\nmkdir -p "$LUX_OUT_X"\nexit 7\n'
    proc = run_wrapped(tmp_path, inner, {'x': {}})
    assert proc.returncode == 7
    assert not (tmp_path / 'out' / 'x' / '_lux.json').exists()


def test_heredoc_marker_cannot_collide(tmp_path):
    inner = "#!/bin/bash\ncat <<'EOF'\nEOF\nmkdir -p \"$LUX_OUT_X\"; touch \"$LUX_OUT_X/f\"\n"
    proc = run_wrapped(tmp_path, inner, {'x': {}})
    assert proc.returncode == 0, proc.stderr
