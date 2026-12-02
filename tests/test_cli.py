import json

import pytest

from catena.__main__ import main
from catena import __version__

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts


@pytest.fixture
def out(monkeypatch):
    """Capture rich output without terminal width wrapping."""
    from io import StringIO
    from rich.console import Console
    import catena.__main__ as cli
    buf = StringIO()
    monkeypatch.setattr(cli, 'console', Console(file=buf, width=200, color_system=None))
    return buf


def test_version(out):
    assert main(['version']) == 0
    assert __version__ in out.getvalue()


def test_plan(out, tmp_path):
    path = write_manifest(tmp_path, tmp_path / 'none.yml', PIPELINE)
    assert main(['plan', str(path)]) == 0
    text = out.getvalue()
    assert 'clean' in text and 'clean (afterok)' in text
    assert '2 jobs, 1 dependencies, no cycles' in text


def test_plan_invalid(out, tmp_path):
    path = write_manifest(tmp_path, tmp_path / 'none.yml',
                          "jobs:\n  - a:\n      job_script: a.py\n      inputs: {x: b.y}\n")
    assert main(['plan', str(path)]) == 1
    assert 'invalid manifest' in out.getvalue()


def test_run_wait_then_status_and_runs(out, fake_cluster, tmp_path, monkeypatch):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    assert main(['run', str(path), '--wait', '--poll', '0', '--run-id', 'r9']) == 0
    assert 'all 2 jobs completed' in out.getvalue()

    import catena.lib.slurmrest as rest
    monkeypatch.setattr(rest.requests, 'get', fake_cluster.get)
    assert main(['status', 'r9']) == 0
    assert 'COMPLETED' in out.getvalue()
    assert main(['runs']) == 0
    assert 'r9' in out.getvalue()


def test_run_wait_reports_failures(out, fake_cluster, tmp_path):
    scripts(tmp_path, report_exit=4)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    assert main(['run', str(path), '--wait', '--poll', '0']) == 1
    assert "1 job(s) did not complete" in out.getvalue()


def test_run_without_wait_prints_follow_up(out, fake_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    assert main(['run', str(path), '--run-id', 'r1']) == 0
    assert 'catena status r1 --watch' in out.getvalue()


def test_status_unknown_run(out, fake_cluster):
    assert main(['status', 'nope']) == 1
    assert 'no recorded run' in out.getvalue()


def test_lux_inspect(out, tmp_path):
    (tmp_path / 'f.txt').write_text('x')
    assert main(['lux', 'seal', str(tmp_path)]) == 0
    assert main(['lux', 'inspect', str(tmp_path)]) == 0
    assert '"kind": "blob"' in out.getvalue()
