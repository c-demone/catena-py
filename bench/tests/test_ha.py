# SPDX-License-Identifier: AGPL-3.0-only
"""E7's harness: the webhook receiver and reading the lease."""
import time

import pytest
import requests

from catena_bench import ha


def test_receiver_records_each_call():
    r = ha.Receiver()
    try:
        for run in ('a', 'b', 'a'):
            assert requests.post(r.url, json={'run_id': run}, timeout=5).ok
        assert len(r.for_run('a')) == 2 and len(r.for_run('b')) == 1
    finally:
        r.close()


def test_holder_pid():
    assert ha.holder_pid('node1:4242:ab12cd34') == 4242
    assert ha.holder_pid('garbage') is None


def test_lease_reads_only_a_live_holder(tmp_path):
    store_mod = pytest.importorskip('catena.store')
    store = store_mod.RunStore(tmp_path / 's.db')
    assert ha.lease(store) is None
    assert store.take_lease('run-watcher', 'h:1:x', ttl=60)
    assert ha.lease(store)['holder'] == 'h:1:x'
    store._q("UPDATE leases SET expires=? WHERE name='run-watcher'", (time.time() - 1,))
    store._db.commit()
    assert ha.lease(store) is None                  # ran out: nobody holds it


def test_manifest_has_the_webhook(tmp_path):
    path = ha.write_manifest(tmp_path, 'dev', 'http://127.0.0.1:9/hook', 8)
    text = path.read_text()
    assert 'notify:\n  - url: http://127.0.0.1:9/hook' in text
    assert 'command: sleep 8' in text and 'afterok: [first]' in text
