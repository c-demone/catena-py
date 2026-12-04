# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Remote mode (profile work_dir), --cluster, cluster: scripts, TLS and ssh tunnels."""
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from catena import Manifest
from catena.__main__ import main
from catena.jobs.slurm import SlurmJob, cluster_script
from catena.lib import connection
from catena.lib.slurmrest import load_profile

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts

REMOTE = ("  remote:\n    backend: slurm\n    api_host: slurm.test\n    api_version: '0.0.40'\n"
          "    work_dir: /home/chris/catena\n")


@pytest.fixture
def remote_cluster(fake_cluster):
    fake_cluster.config.write_text(fake_cluster.config.read_text() + REMOTE)
    return fake_cluster


def remote_manifest(tmp_path, cluster, body=PIPELINE, lux_root=None):
    # write_manifest sets a local lux_root; remote manifests usually leave it out
    path = write_manifest(tmp_path, cluster.config, body)
    text = path.read_text().replace('cluster_profile: test', 'cluster_profile: remote')
    lines = [l for l in text.splitlines() if not l.startswith('lux_root:')]
    if lux_root:
        lines.insert(1, f'lux_root: {lux_root}')
    path.write_text('\n'.join(lines) + '\n')
    return path


# ---------- remote mode ----------

def test_remote_defaults_point_at_the_cluster(remote_cluster, tmp_path):
    scripts(tmp_path)
    path = remote_manifest(tmp_path, remote_cluster)
    m = Manifest(str(path), _submit=False, run_id='r1').open()
    assert m.remote and m.lux_root == '/home/chris/catena/lux'
    job = m.jobs[0].request.job
    body = m.jobs[0].payload()['job']
    assert body['current_working_directory'] == '/home/chris/catena'
    assert body['standard_output'] == '/home/chris/catena/r1.clean.%j.out'
    assert body['standard_error'] == '/home/chris/catena/r1.clean.%j.err'
    env = dict(e.split('=', 1) for e in body['environment'])
    assert env['LUX_OUT_RATES'] == '/home/chris/catena/lux/r1/clean/rates'
    assert env['PATH'] == '/usr/local/bin:/usr/bin:/bin'
    assert 'HOME' not in env
    assert m.jobs[0].script.startswith('#!/bin/bash -l')
    # nothing was created locally
    assert not (tmp_path / 'lux').exists()
    record = m.run_record()
    assert record['remote'] and record['log_dir'] == '/home/chris/catena'


def test_remote_lux_root_and_log_dir_from_config(remote_cluster, tmp_path):
    cfg = remote_cluster.config
    cfg.write_text(cfg.read_text() + "    log_dir: /scratch/chris/logs\n")
    scripts(tmp_path)
    path = remote_manifest(tmp_path, remote_cluster, lux_root='/scratch/chris/lux')
    m = Manifest(str(path), _submit=False, run_id='r2').open()
    body = m.jobs[1].payload()['job']
    assert body['standard_output'] == '/scratch/chris/logs/r2.report.%j.out'
    env = dict(e.split('=', 1) for e in body['environment'])
    assert env['LUX_IN_RATES'] == '/scratch/chris/lux/r2/clean/rates'


def test_remote_paths_must_be_absolute(remote_cluster, tmp_path):
    scripts(tmp_path)
    path = remote_manifest(tmp_path, remote_cluster, lux_root='~/lux')
    with pytest.raises(ValueError, match='absolute path on the cluster'):
        Manifest(str(path), _submit=False).open()


def test_cluster_override(remote_cluster, tmp_path):
    scripts(tmp_path)
    path = write_manifest(tmp_path, remote_cluster.config, PIPELINE)   # says 'test'
    m = Manifest(str(path), _submit=False, cluster=f'remote@{remote_cluster.config}')
    m.plan()
    assert m.cluster_profile == 'remote' and m.remote


def test_cli_plan_and_run_with_cluster(remote_cluster, tmp_path, capsys):
    scripts(tmp_path)
    path = write_manifest(tmp_path, remote_cluster.config, PIPELINE)
    assert main(['plan', str(path), '--cluster', f'remote@{remote_cluster.config}']) == 0
    assert main(['run', str(path), '--cluster', f'remote@{remote_cluster.config}',
                 '--run-id', 'r3']) == 0
    assert remote_cluster.requests[0]['job']['current_working_directory'] == '/home/chris/catena'


# ---------- cluster: scripts ----------

@pytest.mark.parametrize('path,args,command,line', [
    ('/home/me/train.py', ['--lr', '0.1'], None, 'exec python3 /home/me/train.py --lr 0.1'),
    ('~/model.R', None, None, 'exec Rscript "$HOME"/model.R'),
    ('bin/tool', ['a b'], None, "exec bin/tool 'a b'"),
    ('/p/solve.m', None, None, 'cd /p && exec matlab -batch solve'),
    ('/p/run.py', None, 'mpirun -n 4 python3', 'exec mpirun -n 4 python3 /p/run.py'),
])
def test_cluster_script(path, args, command, line):
    script, _ = cluster_script(path, args, command)
    assert script.startswith('#!/bin/bash') and script.rstrip().endswith(line)


def test_cluster_script_in_a_manifest(fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - train:\n      job_script: cluster:/opt/models/train.py\n"
                          "      job_script_args: ['--epochs', '3']\n")
    m = Manifest(str(path), _submit=False).open()
    assert 'exec python3 /opt/models/train.py --epochs 3' in m.jobs[0].script
    assert main(['plan', str(path)]) == 0


# ---------- TLS and tunnels ----------

def _profile(tmp_path, extra):
    cfg = tmp_path / 'c.yml'
    cfg.write_text("clusters:\n  x:\n    backend: slurm\n    api_host: h.example\n" + extra)
    return load_profile(f'x@{cfg}')


def test_tls_verify_values(tmp_path):
    assert connection.Endpoint('x', _profile(tmp_path, "    api_proto: https\n")).verify is True
    ep = connection.Endpoint('x', _profile(tmp_path, "    api_proto: https\n    tls_verify: false\n"))
    assert ep.verify is False and 'not verified' in ep.describe()
    ca = tmp_path / 'site-ca.pem'
    ca.write_text('-----BEGIN CERTIFICATE-----\n')
    ep = connection.Endpoint('x', _profile(tmp_path, f"    api_proto: https\n    tls_verify: {ca}\n"))
    assert ep.verify == str(ca) and ep.root() == 'https://h.example:6820'
    with pytest.raises(connection.ClusterConnectionError, match='CA bundle not found'):
        connection.Endpoint('x', _profile(tmp_path, "    tls_verify: /nope.pem\n"))


class _Ping(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({'pings': [{'hostname': 'behind-tunnel', 'pinged': 'UP'}],
                           'paths': {'/slurm/v0.0.40/ping/': {}}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


FAKE_SSH = r'''#!{python}
# stands in for `ssh -N -L 127.0.0.1:LPORT:HOST:PORT target`: forwards for real
import socket, sys, threading
spec = sys.argv[sys.argv.index('-L') + 1]
_, lport, host, port = spec.split(':')
open({log!r}, 'w').write(' '.join(sys.argv[1:]))
srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(('127.0.0.1', int(lport))); srv.listen()
def pipe(a, b):
    try:
        while (d := a.recv(65536)):
            b.sendall(d)
    except OSError:
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass
while True:
    c, _ = srv.accept()
    u = socket.create_connection(('127.0.0.1', int(port)))
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
'''


def test_ssh_tunnel(fake_cluster, tmp_path, monkeypatch, capsys):
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Ping)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log = tmp_path / 'ssh-args'
    ssh = tmp_path / 'bin' / 'ssh'
    ssh.write_text(FAKE_SSH.format(python=sys.executable, log=str(log)))
    ssh.chmod(0o755)
    cfg = fake_cluster.config
    cfg.write_text(cfg.read_text() + "  tunnelled:\n    backend: slurm\n    api_host: slurm-head\n"
                   f"    api_port: '{server.server_port}'\n    api_version: '0.0.40'\n"
                   "    ssh_tunnel: chris@login.example.org\n")
    import requests
    monkeypatch.setattr(requests, 'get', requests.api.get)   # real HTTP for this test
    try:
        assert main(['check', '--cluster', f'tunnelled@{cfg}']) == 0
        assert 'controller behind-tunnel: UP' in capsys.readouterr().out
        args = log.read_text()
        assert 'BatchMode=yes' in args and f':slurm-head:{server.server_port}' in args
        assert args.endswith('chris@login.example.org')
    finally:
        connection.reset()
        server.shutdown()


def test_ssh_tunnel_failure_is_explained(fake_cluster, tmp_path):
    ssh = tmp_path / 'bin' / 'ssh'
    ssh.write_text('#!/bin/sh\necho "Permission denied (publickey)." >&2\nexit 255\n')
    ssh.chmod(0o755)
    ep = connection.Endpoint('t', _profile(tmp_path, "    ssh_tunnel: me@login\n"))
    with pytest.raises(connection.ClusterConnectionError, match='Permission denied.*without a password'):
        ep.root()
