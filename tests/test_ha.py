# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Several replicas on one run store: one run watcher at a time, streams that resume."""
import time

from catena import Manifest
from catena.identity import Authenticator, Principal, current
from catena.notify import RunWatcher
from catena.store import open_store

from conftest import write_manifest
from test_notify import hooks, manifest_with  # noqa: F401 (fixture)
from test_serve import api, submitted  # noqa: F401 (fixture)


def test_one_holder_at_a_time_and_takeover():
    store = open_store()
    assert store.take_lease('w', 'a', ttl=60)
    assert not store.take_lease('w', 'b', ttl=60)
    assert store.take_lease('w', 'a', ttl=60)              # renewing
    store._q("UPDATE leases SET expires=? WHERE name='w'", (time.time() - 1,))
    store._db.commit()
    assert store.take_lease('w', 'b', ttl=60)              # a's lease ran out
    store.release_lease('w', 'b')
    assert store.take_lease('w', 'a', ttl=60)


def test_only_the_lease_holder_watches(fake_cluster, tmp_path, hooks):
    path = manifest_with(tmp_path, fake_cluster, "  - url: https://hooks.example/w\n")
    Manifest(str(path), _submit=False, run_id='h1').open().submit()
    first, second = RunWatcher(interval=0), RunWatcher(interval=0)
    assert first.check() == 1
    assert second.check() == -1                            # first still holds it
    first.stop()                                           # releases the lease
    assert second.check() == 0                             # already sent, once
    assert [h['json']['run_id'] for h in hooks] == ['h1']


def test_the_watcher_acts_as_the_runs_owner(fake_cluster, tmp_path, hooks):
    path = manifest_with(tmp_path, fake_cluster, "  - url: https://hooks.example/w\n")
    from catena.identity import acting_as
    with acting_as(Principal('alice')):
        Manifest(str(path), _submit=False, run_id='h2').open().submit()
    seen = []

    class Known(Authenticator):
        def principal_for(self, name):
            return Principal(name, slurm_user=f'{name}_u')

    import catena.runs as runs
    refresh = runs.Run.refresh

    def spy(self, *a, **k):
        seen.append(current().slurm_user if current() else None)
        return refresh(self, *a, **k)
    runs.Run.refresh = spy
    try:
        assert RunWatcher(interval=0, principal_for=Known().principal_for).check() == 1
    finally:
        runs.Run.refresh = refresh
    assert seen == ['alice_u']


def _events(body):
    out, ev = [], {}
    for line in body.splitlines():
        if not line:
            if ev:
                out.append(ev)
            ev = {}
        elif ': ' in line:
            k, v = line.split(': ', 1)
            ev[k] = v
    return out


def test_run_stream_resumes_after_the_last_event(api, fake_cluster, tmp_path):
    submitted(api, fake_cluster, tmp_path, 'h3')
    with api.stream('GET', '/api/v1/runs/h3/stream?interval=0.5') as r:
        first = [e for e in _events(''.join(r.iter_text())) if e['event'] == 'event']
    ids = [int(e['id']) for e in first]
    assert len(ids) > 2 and ids == sorted(ids)
    with api.stream('GET', '/api/v1/runs/h3/stream?interval=0.5',
                    headers={'Last-Event-ID': str(ids[1])}) as r:
        again = [int(e['id']) for e in _events(''.join(r.iter_text())) if e['event'] == 'event']
    assert again == ids[2:]


def test_log_stream_resumes_where_it_stopped(api, fake_cluster, tmp_path):
    path = write_manifest(tmp_path, fake_cluster.config,
                          "jobs:\n  - say:\n      command: echo hello; echo world\n")
    assert api.post('/api/v1/runs', json={'path': str(path), 'run_id': 'h4'}).status_code == 201
    url = '/api/v1/runs/h4/jobs/say/logs/stream?interval=0.5'
    with api.stream('GET', url) as r:
        logs = [e for e in _events(''.join(r.iter_text())) if e['event'] == 'log']
    import json
    whole = ''.join(json.loads(e['data'])['text'] for e in logs)
    sent = int(logs[-1]['id'])
    assert 'hello' in whole and sent == len(whole)
    with api.stream('GET', url, headers={'Last-Event-ID': str(sent)}) as r:
        assert not [e for e in _events(''.join(r.iter_text())) if e['event'] == 'log']
