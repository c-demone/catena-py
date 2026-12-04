# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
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


# ---------- catena check ----------

class _Resp:
    def __init__(self, payload=None, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


def _slurmrestd(versions, ping_host='slurm'):
    paths = {f'/slurm/v{v}/ping/': {} for v in versions}
    paths['/openapi/v3'] = {}

    def get(url, headers=None, **kw):
        if url.endswith('/openapi/v3'):
            return _Resp({'paths': paths})
        if url.endswith('/ping'):
            version = url.split('/slurm/v')[1].split('/')[0]
            if version not in versions:
                return _Resp(None, 404)
            return _Resp({'pings': [{'hostname': ping_host, 'pinged': 'UP'}]})
        raise AssertionError(url)
    return get


def test_check_ok(out, fake_cluster, monkeypatch):
    import catena.lib.slurmrest as rest
    monkeypatch.setattr(rest.requests, 'get', _slurmrestd(['0.0.40', '0.0.39']))
    assert main(['check', '--cluster', f'test@{fake_cluster.config}']) == 0
    text = out.getvalue()
    assert 'controller slurm: UP' in text
    assert 'API v0.0.40 is served' in text and '0.0.40, 0.0.39' in text


def test_check_reports_unserved_version(out, fake_cluster, monkeypatch):
    import catena.lib.slurmrest as rest
    monkeypatch.setattr(rest.requests, 'get', _slurmrestd(['0.0.41']))
    assert main(['check', '--cluster', f'test@{fake_cluster.config}']) == 1
    text = out.getvalue()
    assert 'API v0.0.40 is not served' in text and '0.0.41' in text


def test_log_level_accepted_after_subcommand(out):
    assert main(['version', '--log-level', 'DEBUG']) == 0
    assert main(['--log-level', 'DEBUG', 'version']) == 0


def test_served_versions_and_read_json():
    from catena.lib.slurmrest import read_json, served_versions
    spec = {'paths': {'/slurm/v0.0.39/ping/': {}, '/slurm/v0.0.40/job/{id}': {},
                      '/slurmdb/v0.0.40/jobs/': {}, '/openapi/v3': {}}}
    assert served_versions(spec) == ['0.0.40', '0.0.39']
    with pytest.raises(RuntimeError, match='catena check'):
        read_json(_Resp(None, 404), '0.0.38')
