# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""v0.7.1: webhooks when a run ends."""
import pytest
import requests

from catena import Manifest
from catena.notify import RunWatcher, body, expand
from catena.runs import Run

from conftest import FakeResponse, write_manifest
from test_operations import THREE, three_scripts


class Sent(list):
    answers: list


@pytest.fixture
def hooks(fake_cluster, monkeypatch):
    """Webhook POSTs land here; everything else still goes to the fake slurmrestd."""
    sent, answers = Sent(), []
    slurm_post = requests.post

    def post(url, data=None, json=None, headers=None, **kw):
        if url.startswith('https://hooks.'):
            sent.append({'url': url, 'json': json})
            return FakeResponse({}, status=answers.pop(0) if answers else 200)
        return slurm_post(url, data=data, headers=headers, **kw)
    monkeypatch.setattr(requests, 'post', post)
    sent.answers = answers
    return sent


def manifest_with(tmp_path, fake_cluster, notify, stats_exit=0):
    three_scripts(tmp_path, stats_exit=stats_exit)
    return write_manifest(tmp_path, fake_cluster.config, f"notify:\n{notify}\n{THREE}")


def run(path, run_id):
    m = Manifest(str(path), _submit=False, run_id=run_id).open()
    m.submit()
    r = Run.load(run_id)
    r.refresh()
    return r


def test_sent_once_when_the_run_ends(fake_cluster, tmp_path, monkeypatch, hooks):
    monkeypatch.setenv('HOOK_TOKEN', 's3cret')
    path = manifest_with(tmp_path, fake_cluster,
                         "  - url: https://hooks.example/run/${HOOK_TOKEN}\n")
    r = run(path, 'n1')
    r.refresh()
    r.refresh()
    assert len(hooks) == 1
    assert hooks[0]['url'] == 'https://hooks.example/run/s3cret'
    data = hooks[0]['json']
    assert data['status'] == 'COMPLETED' and data['run_id'] == 'n1'
    assert data['jobs'] == {'clean': 'COMPLETED', 'stats': 'COMPLETED', 'report': 'COMPLETED'}
    assert data['text'].startswith('catena: pipeline.yml run n1 COMPLETED')
    # the secret stays out of the run store
    assert r.record['notify'][0]['url'] == 'https://hooks.example/run/${HOOK_TOKEN}'
    notified = [e for e in r.events() if e['kind'] == 'notified']
    assert notified == [notified[0]] and notified[0]['data'] == \
        {'host': 'hooks.example', 'ok': True, 'status': 200}


def test_only_the_endings_asked_for(fake_cluster, tmp_path, hooks):
    path = manifest_with(tmp_path, fake_cluster,
                         "  - url: https://hooks.example/a\n    on: [failed]\n"
                         "    format: slack\n", stats_exit=1)
    run(path, 'n2')
    assert len(hooks) == 1
    assert list(hooks[0]['json']) == ['text']
    assert 'FAILED' in hooks[0]['json']['text'] and 'stats failed' in hooks[0]['json']['text']
    path = manifest_with(tmp_path, fake_cluster,
                         "  - url: https://hooks.example/a\n    on: [failed]\n", stats_exit=0)
    run(path, 'n3')
    assert len(hooks) == 1                            # completed: not asked for


def test_a_missing_variable_is_recorded(fake_cluster, tmp_path, hooks, monkeypatch):
    monkeypatch.delenv('NOT_SET_HOOK', raising=False)
    path = manifest_with(tmp_path, fake_cluster, "  - url: '${NOT_SET_HOOK}'\n")
    r = run(path, 'n4')
    assert hooks == []
    failed = [e for e in r.events() if e['kind'] == 'notify_failed']
    assert 'NOT_SET_HOOK' in failed[0]['data']['error']


def test_server_errors_are_retried_then_recorded(fake_cluster, tmp_path, hooks, monkeypatch):
    monkeypatch.setattr('catena.notify.time.sleep', lambda s: None)
    hooks.answers.extend([502, 503])
    path = manifest_with(tmp_path, fake_cluster,
                         "  - url: https://hooks.example/x\n    format: discord\n")
    r = run(path, 'n5')
    assert len(hooks) == 2 and list(hooks[0]['json']) == ['content']
    assert [e['data'] for e in r.events() if e['kind'] == 'notify_failed'] == \
        [{'host': 'hooks.example', 'ok': False, 'status': 503}]


def test_cancelling_sends_too(fake_cluster, tmp_path, hooks):
    path = manifest_with(tmp_path, fake_cluster, "  url: https://hooks.example/c\n")
    m = Manifest(str(path), _submit=False, run_id='n6').open()
    m.submit()
    for rec in fake_cluster.jobs.values():
        rec['state'] = 'RUNNING'
    Run.load('n6').cancel()
    assert hooks[0]['json']['status'] == 'CANCELLED'


def test_the_watcher_sends_for_runs_nobody_watches(fake_cluster, tmp_path, hooks):
    path = manifest_with(tmp_path, fake_cluster, "  - url: https://hooks.example/w\n")
    m = Manifest(str(path), _submit=False, run_id='n7').open()
    m.submit()                                         # no refresh: still RUNNING in the store
    plain = write_manifest(tmp_path, fake_cluster.config, THREE, name='plain.yml')
    Manifest(str(plain), _submit=False, run_id='n8').open().submit()
    watcher = RunWatcher(interval=0)
    assert watcher.check() == 1                        # only the run with webhooks
    assert [h['json']['run_id'] for h in hooks] == ['n7']
    assert watcher.check() == 0


def test_bad_notify_is_refused(fake_cluster, tmp_path):
    path = manifest_with(tmp_path, fake_cluster, "  - url: ftp://x\n")
    with pytest.raises(Exception, match='https'):
        Manifest(str(path)).plan()


def test_expand_and_formats(monkeypatch):
    monkeypatch.setenv('A', 'x')
    assert expand('https://h/${A}/$B') == 'https://h/x/$B'
    with pytest.raises(KeyError):
        expand('${NOPE_NOT_SET}')
    assert body('slack', {'text': 't', 'run_id': 'r'}) == {'text': 't'}
    assert body('json', {'text': 't'}) == {'text': 't'}
