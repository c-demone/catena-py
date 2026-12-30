# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Submitting when slurmrestd misbehaves (test plan E1): a connection that drops after
the job was accepted must not submit it twice, and one that drops before must not stop
the run."""
import pytest

import catena.jobs.slurm as slurm_module
from catena import Manifest

from conftest import write_manifest

CHAIN = """
jobs:
  - a:
      job_script: job.sh
  - b:
      job_script: job.sh
      dependencies: {afterok: a}
  - c:
      job_script: job.sh
      dependencies: {afterok: b}
"""


@pytest.fixture
def chain(fake_cluster, tmp_path, monkeypatch):
    monkeypatch.setattr(slurm_module, 'SUBMIT_BACKOFF', 0)       # no waiting in tests
    (tmp_path / 'job.sh').write_text('#!/bin/bash\ntrue\n')
    path = write_manifest(tmp_path, fake_cluster.config, CHAIN)
    return Manifest(str(path), _submit=False, run_id='run-e1').open()


def names(fake):
    return [r['name'] for r in fake.jobs.values()]


def test_every_job_carries_its_tag(chain, fake_cluster):
    chain.submit()
    assert [r['job']['comment'] for r in fake_cluster.requests] == \
        ['catena:run-e1:a', 'catena:run-e1:b', 'catena:run-e1:c']


def test_a_lost_answer_finds_the_job_instead_of_submitting_it_again(chain, fake_cluster):
    fake_cluster.faults = [None, 'drop-answer']       # b is accepted, its answer is lost
    chain.submit()
    assert names(fake_cluster) == ['a', 'b', 'c']   # b once, not twice
    assert chain.jobs.dag.get_job('b').jobid == 101
    # c still waits for the b slurmctld really has
    assert fake_cluster.requests[-1]['job']['dependency'] == 'afterok:101'
    assert chain.jobs.wait(poll_time=0) == {'a': 'COMPLETED', 'b': 'COMPLETED',
                                            'c': 'COMPLETED'}


def test_a_refused_connection_is_tried_again(chain, fake_cluster):
    fake_cluster.faults = ['refuse', 'refuse', 503]
    chain.submit()
    assert names(fake_cluster) == ['a', 'b', 'c']


def test_giving_up_says_what_to_do(chain, fake_cluster, monkeypatch):
    monkeypatch.setenv('CATENA_SUBMIT_ATTEMPTS', '2')
    fake_cluster.faults = [None, 'refuse', 'refuse']
    with pytest.raises(RuntimeError, match=r"'b' failed after 2 attempts.*catena retry"):
        chain.submit()
    assert names(fake_cluster) == ['a']


def test_a_comment_the_manifest_sets_is_kept(fake_cluster, tmp_path, monkeypatch):
    monkeypatch.setattr(slurm_module, 'SUBMIT_BACKOFF', 0)
    (tmp_path / 'job.sh').write_text('#!/bin/bash\ntrue\n')
    path = write_manifest(tmp_path, fake_cluster.config, """
jobs:
  - a:
      job_script: job.sh
      comment: nightly build
""")
    fake_cluster.faults = ['drop-answer']
    m = Manifest(str(path), _submit=False, run_id='r2').open()
    m.submit()
    assert fake_cluster.requests[0]['job']['comment'] == 'catena:r2:a nightly build'
    assert names(fake_cluster) == ['a']


def test_a_run_stopped_half_way_is_recorded_and_retry_finishes_it(chain, fake_cluster,
                                                                   monkeypatch):
    """The run and each job id are stored as they happen, so a catena that stops (or is
    killed) between two submits leaves a run `catena retry` can finish."""
    from catena.runs import Run
    monkeypatch.setenv('CATENA_SUBMIT_ATTEMPTS', '1')
    fake_cluster.faults = [None, 'refuse']
    with pytest.raises(RuntimeError):
        chain.submit()
    run = Run.load('run-e1')
    assert {j['name']: j.get('jobid') for j in run.record['jobs']} == \
        {'a': '100', 'b': None, 'c': None}
    assert [e['kind'] for e in run.events() if e['job'] == 'a'][:1] == ['job_submitted']

    chain.jobs.wait(poll_time=0)                      # a completes
    retry = Manifest.retry_of(Run.load('run-e1'), run_id='run-e1-retry').open()
    retry.submit()
    assert names(fake_cluster) == ['a', 'b', 'c']   # a is reused, not run again


def test_retry_asks_the_cluster_before_trusting_the_run_store(chain, fake_cluster):
    """A catena that stopped before it saw its jobs finish leaves them PENDING in the
    store. Retry checks with the cluster first, so finished jobs aren't run again."""
    from catena.runs import Run
    chain.submit()                                # all three complete in FakeSlurm, unseen
    run = Run.load('run-e1')
    assert all(j.state in (None, 'PENDING') for j in run.jobs)
    fake_cluster.jobs[102]['state'] = 'FAILED'    # c failed
    retry = Manifest.retry_of(run, run_id='run-e1-retry').open()
    retry.submit()
    assert names(fake_cluster) == ['a', 'b', 'c', 'c']    # only c again


def test_retry_refuses_while_jobs_are_still_running(chain, fake_cluster):
    from catena.runs import Run
    chain.submit()
    fake_cluster.jobs[101]['state'] = 'RUNNING'
    fake_cluster.jobs[102]['state'] = 'PENDING'
    with pytest.raises(ValueError, match=r'2 jobs of run run-e1 are still pending or running'
                                         r'.*catena cancel run-e1'):
        Manifest.retry_of(Run.load('run-e1'), run_id='x')


def test_a_job_accepted_but_never_recorded_is_found_by_its_tag(chain, fake_cluster,
                                                               monkeypatch):
    """catena killed between Slurm's answer and writing the job id down: the retry finds
    the job by its tag and doesn't submit it again."""
    from catena.runs import Run
    from catena.store import RunStore
    real = RunStore.set_job_id

    def killed_after_a(self, run_id, job, job_id):
        if job == 'b':
            raise KeyboardInterrupt            # what kill -9 looks like from here
        return real(self, run_id, job, job_id)
    monkeypatch.setattr(RunStore, 'set_job_id', killed_after_a)
    with pytest.raises(KeyboardInterrupt):
        chain.submit()
    monkeypatch.setattr(RunStore, 'set_job_id', real)
    assert {j.name: j.jobid for j in Run.load('run-e1').jobs} == {'a': '100', 'b': None,
                                                                  'c': None}
    retry = Manifest.retry_of(Run.load('run-e1'), run_id='run-e1-retry').open()
    retry.submit()
    assert names(fake_cluster) == ['a', 'b', 'c']       # b once, c submitted by the retry
    assert Run.load('run-e1').job('b').jobid == '101'


def test_catena_status_finds_a_job_that_was_accepted_but_not_recorded(chain, fake_cluster,
                                                                       monkeypatch):
    """The same kill, but at the last job: Slurm has every job and nothing needs a retry,
    so the job would stay unknown to the run store. A refresh (catena status, the server's
    watcher) finds it by its tag (test plan E1.3, seen once in CI)."""
    from catena.runs import Run
    from catena.store import RunStore
    real = RunStore.set_job_id

    def killed_after_b(self, run_id, job, job_id):
        if job == 'c':
            raise KeyboardInterrupt
        return real(self, run_id, job, job_id)
    monkeypatch.setattr(RunStore, 'set_job_id', killed_after_b)
    with pytest.raises(KeyboardInterrupt):
        chain.submit()
    monkeypatch.setattr(RunStore, 'set_job_id', real)
    run = Run.load('run-e1')
    assert run.job('c').jobid is None
    run.refresh(events=False)
    assert run.job('c').jobid == '102'
    assert Run.load('run-e1').refresh(events=False)['c'] == 'COMPLETED'
