# SPDX-License-Identifier: AGPL-3.0-only
"""E6's harness: seeding a store, loading catena serve, the query plans."""
import json
import shutil
import sys
from pathlib import Path

import pytest

from catena_bench import api

catena_store = pytest.importorskip('catena.store')


def test_size_of():
    assert api.size_of('100k') == 100_000 and api.size_of('0') == 0
    assert api.size_of('2500') == 2500 and api.size_of('1.5k') == 1500


def test_seed_store_once(tmp_path):
    url = str(tmp_path / 's.db')
    first = api.seed_store(url, 200, events=30, seed=6)
    assert first['runs'] == 200 and 20 <= first['events'] / 200 <= 32
    again = api.seed_store(url, 200, events=30, seed=6)
    assert again.get('skipped')
    store = catena_store.open_store(url)
    rows = store.list_runs(5)
    assert len(rows) == 5 and all(r['status'] in ('COMPLETED', 'FAILED') for r in rows)
    assert rows[0]['submitted'] >= rows[-1]['submitted']
    run = store.get_run(rows[0]['run_id'])
    assert len(run['jobs']) == rows[0]['job_count'] >= 3
    assert store.events(run['run_id'])[0]['kind'] == 'run_submitted'
    # the same seed, the same history
    other = tmp_path / 't.db'
    api.seed_store(str(other), 200, events=30, seed=6)
    assert api.sample_runs(url, 10) == api.sample_runs(str(other), 10)


def test_explain_shows_the_runs_list_using_its_index(tmp_path):
    url = str(tmp_path / 's.db')
    api.seed_store(url, 50, seed=6)
    text = '\n'.join(api.explain(url))
    assert 'runs list' in text and 'runs_submitted' in text


@pytest.mark.skipif(shutil.which('catena') is None, reason='catena is not on PATH')
def test_load_against_catena_serve(tmp_path):
    pytest.importorskip('fastapi')
    url = str(tmp_path / 's.db')
    api.seed_store(url, 100, seed=6)
    cmd = 'catena serve --host 127.0.0.1 --port {port} --token {api_token} --watch 0'
    with api.Server(cmd, url, tmp_path / 'serve.log', {**__import__('os').environ}) as server:
        m = api.load(server.url, server.token, rate=20, seconds=2,
                     run_ids=api.sample_runs(url, 20))
        assert server.rss_mb()
    assert m['errors'] == 0 and m['requests'] == 40
    assert {'list_p95_ms', 'detail_p95_ms'} <= set(m)
