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


def test_run_stream_sends_an_event_stored_late_with_an_earlier_time(api, fake_cluster, tmp_path):
    # A driver's event can be stored after newer ones, with its own (earlier) time.
    # The stream sends events in id order, each once, so it isn't skipped (E6).
    submitted(api, fake_cluster, tmp_path, 'h5')
    store = open_store()
    store.add_event('h5', None, 'late', {'n': 1}, ts=1.0)
    with api.stream('GET', '/api/v1/runs/h5/stream?interval=0.5') as r:
        got = [e for e in _events(''.join(r.iter_text())) if e['event'] == 'event']
    ids = [int(e['id']) for e in got]
    assert ids == sorted(set(ids))
    assert any('"late"' in e['data'] for e in got)
    assert any('"run_submitted"' in e['data'] for e in got)   # and the ones before it


def test_streams_of_one_run_share_its_refresh(api, fake_cluster, tmp_path):
    # 100 people watching one run cost the cluster one look per interval (E6)
    import catena.runs as runs
    from catena.server import app as server
    submitted(api, fake_cluster, tmp_path, 'h6')
    calls = []
    refresh = runs.Run.refresh

    def counting(self, *a, **k):
        calls.append(self.run_id)
        return refresh(self, *a, **k)
    runs.Run.refresh = counting
    try:
        server._refreshed_at.pop('h6', None)
        run = runs.Run.load('h6')
        for _ in range(5):
            server._shared_refresh(run, every=60)
    finally:
        runs.Run.refresh = refresh
    assert calls == ['h6']


def test_the_lease_is_short_whatever_the_watch_interval(fake_cluster, tmp_path):
    # E7: with the default 60 s watcher the lease lasted three intervals (180 s) and was
    # renewed only on a pass, so a killed holder left webhooks waiting up to 4 minutes.
    # Now it lasts 30 s and every watcher looks at it every 10 s, whatever the interval.
    slow = RunWatcher(interval=60)
    assert slow.tick == 10 and slow.ttl == 30
    quick = RunWatcher(interval=2)
    assert quick.tick == 2 and quick.ttl == 30
    store = open_store()
    assert slow.renew()
    row = store._q("SELECT expires FROM leases WHERE name='run-watcher'").fetchone()
    assert row['expires'] - time.time() <= 31
    # the holder is killed (no release): its lease runs out, and the next look takes it
    assert not quick.renew()
    store._q("UPDATE leases SET expires=? WHERE name='run-watcher'", (time.time() - 1,))
    store._db.commit()
    assert quick.renew() and quick.check() == 0


def test_a_watcher_takes_over_and_looks_at_once(fake_cluster, tmp_path, hooks):
    # The replica that held the lease may have stopped mid-pass: the new holder looks
    # at the runs as soon as it has the lease, not an interval later.
    path = manifest_with(tmp_path, fake_cluster, "  - url: https://hooks.example/t\n")
    Manifest(str(path), _submit=False, run_id='h7').open().submit()
    w = RunWatcher(interval=3600)
    w.TICK = 0.05
    w.start()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not hooks:
            time.sleep(0.05)
    finally:
        w.stop()
    assert [h['json']['run_id'] for h in hooks] == ['h7']
