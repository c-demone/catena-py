# SPDX-License-Identifier: AGPL-3.0-only
"""The fault proxy: it must pass requests through untouched, throw away exactly the
answer it was told to, and refuse connections while "slurmrestd is down"."""
import http.server
import json
import threading
import time

import pytest
import requests

from catena_bench import faults
from catena_bench.runner import fault_reason


@pytest.fixture
def upstream():
    """A stand-in slurmrestd that counts the jobs it accepts."""
    accepted = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length']))
            accepted.append(json.loads(body))
            out = json.dumps({'job_id': 100 + len(accepted), 'errors': []}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):
            out = b'{"pings": []}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], accepted
    server.shutdown()


def submit(port, n):
    return requests.post(f'http://127.0.0.1:{port}/slurm/v0.0.40/job/submit',
                         json={'job': {'name': f'j{n}'}}, timeout=5)


def test_requests_pass_through(upstream):
    port, accepted = upstream
    proxy = faults.FaultProxy('127.0.0.1', port)
    try:
        assert submit(proxy.port, 1).json()['job_id'] == 101
        assert requests.get(f'http://127.0.0.1:{proxy.port}/slurm/v0.0.40/ping').ok
        assert len(accepted) == 1
    finally:
        proxy.close()


def test_a_dropped_answer_was_still_accepted(upstream):
    port, accepted = upstream
    proxy = faults.FaultProxy('127.0.0.1', port)
    proxy.drop_submits = {2}
    try:
        submit(proxy.port, 1)
        with pytest.raises(requests.exceptions.ConnectionError):
            submit(proxy.port, 2)
        assert [a['job']['name'] for a in accepted] == ['j1', 'j2']   # j2 went in
        assert proxy.dropped == 1
        assert submit(proxy.port, 3).ok
    finally:
        proxy.close()


def test_down_refuses_until_it_is_up_again(upstream):
    port, accepted = upstream
    proxy = faults.FaultProxy('127.0.0.1', port)
    proxy.refuse_until = time.monotonic() + 0.5
    try:
        with pytest.raises(requests.exceptions.ConnectionError):
            submit(proxy.port, 1)
        assert accepted == []
        time.sleep(0.6)
        assert submit(proxy.port, 2).ok
    finally:
        proxy.close()


def test_faulty_profile_copies_the_users_profile(tmp_path, monkeypatch, upstream):
    monkeypatch.setenv('CATENA_HOME', str(tmp_path))
    (tmp_path / 'conf.yml').write_text(
        "version: 1.0\nclusters:\n  dev:\n    backend: slurm\n    api_host: ctl\n"
        "    api_port: '6820'\n    api_version: '0.0.40'\n")
    assert faults.upstream_of('dev') == ('ctl', 6820)
    proxy = faults.FaultProxy('127.0.0.1', upstream[0])
    try:
        ref = faults.faulty_profile('dev', proxy, tmp_path / 'faulty.yml')
        assert ref == f"dev@{tmp_path / 'faulty.yml'}"
        text = (tmp_path / 'faulty.yml').read_text()
        assert f"api_port: '{proxy.port}'" in text and 'api_version' in text
        assert 'ctl' in (tmp_path / 'conf.yml').read_text()     # the original is untouched
    finally:
        proxy.close()


def test_which_faults_apply_to_which_tools():
    assert fault_reason({'start': 'x', 'rest': True}, 'lost-answer', {}) is None
    assert 'slurmctld directly' in fault_reason({'start': 'x'}, 'lost-answer', {})
    assert 'root' in fault_reason({'start': 'x'}, 'ctld-restart', {})
    assert fault_reason({'start': 'x'}, 'ctld-restart', {'ctld_restart': 'sudo x'}) is None
    assert 'no start' in fault_reason({}, 'kill-client', {})
    assert 'unknown' in fault_reason({'start': 'x'}, 'meteor', {})
