# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Versioned schema migrations (catena.migrations): a new store, a store made by 0.8
upgraded in place, 0.8 still working on the migrated schema (a rolling upgrade),
CATENA_MIGRATE's modes, replicas migrating at once, and `catena migrate`.

These make their own SQLite files. The Postgres side (catena-enterprise's store,
upgrading a 0.8 Postgres database) is tested in catena-enterprise; the last test
here runs on whichever store open_store() gives, so CI's Postgres job covers it too.
"""
import sqlite3
import threading
from pathlib import Path

import pytest

from catena import migrations
from catena.migrations import DEFAULT_ORG, ORG_TABLES, Migration, SchemaOutOfDate
from catena.store import RunStore, open_store

DATA = Path(__file__).parent / 'data'


def store_08(path: Path) -> Path:
    """A SQLite run store as catena 0.8.0 left it, with one run in it."""
    db = sqlite3.connect(path)
    db.executescript((DATA / 'store-0.8.sql').read_text())
    db.commit()
    db.close()
    return path


def versions(store) -> list:
    return sorted(migrations.applied(store))


@pytest.mark.sqlite_only
def test_a_new_store_is_made_by_the_migrations(tmp_path):
    store = RunStore(tmp_path / 'new.db')
    assert versions(store) == [('catena', 4), ('catena', 5), ('catena', 6),
                               ('catena', 7)]
    assert migrations.pending(store) == []
    assert store.meta_get('schema') == '7'
    for table in ORG_TABLES:
        assert 'org_id' in store._columns(table), table
    # bookkeeping tables belong to the server, not an organisation
    for table in ('meta', 'leases', 'schema_migrations'):
        assert 'org_id' not in store._columns(table), table


@pytest.mark.sqlite_only
def test_a_08_store_is_upgraded_in_place(tmp_path):
    store = RunStore(store_08(tmp_path / 'old.db'))
    assert versions(store) == [('catena', 4), ('catena', 5), ('catena', 6),
                               ('catena', 7)]
    run = store.get_run('r08')                       # nothing lost
    assert run['status'] == 'COMPLETED' and run['owner'] == 'alice'
    assert [j['name'] for j in run['jobs']] == ['clean']
    assert store.cluster_rows() == {'hpc': {'backend': 'slurm'}}
    # existing rows belong to the server's one organisation
    for table in ORG_TABLES:
        orgs = {r['org_id'] for r in store._q(f'SELECT org_id FROM {table}')}
        assert orgs <= {DEFAULT_ORG}, table
    assert store._q("SELECT org_id FROM runs").fetchone()['org_id'] == DEFAULT_ORG
    # and new ones too, without the code naming it
    store.add_run({'run_id': 'r09', 'submitted': 2, 'jobs': [{'name': 'a', 'jobid': 7}]})
    assert {r['org_id'] for r in store._q("SELECT org_id FROM jobs")} == {DEFAULT_ORG}
    RunStore(tmp_path / 'old.db')                    # opening again changes nothing
    assert len(migrations.applied(store)) == 4


@pytest.mark.sqlite_only
def test_08_keeps_working_on_the_migrated_schema(tmp_path):
    """A rolling upgrade: 0.8 replicas share the database with 0.9 ones for a while.
    0.8 starting up runs its CREATE TABLE IF NOT EXISTS and ADD COLUMN checks, and writes
    rows without org_id; both work, and the rows get the default organisation."""
    path = store_08(tmp_path / 'old.db')
    RunStore(path)                                   # 0.9 migrates
    db = sqlite3.connect(path)
    for statement in (DATA / 'store-0.8.sql').read_text().split(';'):
        if statement.strip().startswith('CREATE'):   # 0.8's start-up, roughly
            db.execute(statement.replace('CREATE TABLE', 'CREATE TABLE IF NOT EXISTS')
                       .replace('CREATE INDEX', 'CREATE INDEX IF NOT EXISTS')
                       .replace('CREATE UNIQUE INDEX', 'CREATE UNIQUE INDEX IF NOT EXISTS'))
    db.execute("DELETE FROM meta WHERE key='schema'")
    db.execute("INSERT INTO meta VALUES ('schema', '4')")   # what 0.8 writes
    db.execute("INSERT INTO runs (run_id, submitted, owner) VALUES ('from08', 3, 'bob')")
    db.execute("INSERT INTO events (run_id, ts, kind, data) VALUES ('from08', 3, 'x', '{}')")
    db.commit()
    db.close()
    store = RunStore(path)                           # 0.9 again: nothing to do
    assert migrations.pending(store) == []
    assert store.get_run('from08')['owner'] == 'bob'
    assert store._q("SELECT org_id FROM runs WHERE run_id='from08'").fetchone()['org_id'] \
        == DEFAULT_ORG


@pytest.mark.sqlite_only
def test_check_mode_refuses_a_store_that_is_behind(tmp_path, monkeypatch):
    path = store_08(tmp_path / 'old.db')
    monkeypatch.setenv('CATENA_MIGRATE', 'check')
    with pytest.raises(SchemaOutOfDate, match='catena migrate'):
        RunStore(path)
    monkeypatch.setenv('CATENA_MIGRATE', 'off')      # off doesn't look
    assert migrations.pending(RunStore(path)) != []
    monkeypatch.setenv('CATENA_MIGRATE', 'auto')
    RunStore(path)
    monkeypatch.setenv('CATENA_MIGRATE', 'check')    # up to date: opens
    assert RunStore(path).get_run('r08')
    monkeypatch.setenv('CATENA_MIGRATE', 'sometimes')
    with pytest.raises(ValueError, match='CATENA_MIGRATE'):
        RunStore(path)


@pytest.mark.sqlite_only
def test_a_failed_migration_leaves_nothing_behind(tmp_path):
    store = RunStore(tmp_path / 's.db')

    def half_done(s):
        s._db.execute('CREATE TABLE half (x TEXT)')
        s._db.execute("ALTER TABLE runs ADD COLUMN half TEXT")
        raise RuntimeError('broken migration')
    broken = Migration('test', 1, 'fails part way', half_done)
    with pytest.raises(RuntimeError, match='broken migration'):
        migrations.apply(store, [broken])
    assert not store._has_table('half')
    assert 'half' not in store._columns('runs')
    assert ('test', 1) not in migrations.applied(store)
    assert migrations.pending(store, [broken]) == [broken]


@pytest.mark.sqlite_only
def test_replicas_starting_together_apply_each_migration_once(tmp_path, monkeypatch):
    path = store_08(tmp_path / 'old.db')
    calls = []

    def slow(s):
        calls.append(threading.get_ident())
        s._db.execute("ALTER TABLE runs ADD COLUMN extra TEXT")   # fails if run twice
    extra = Migration('test', 1, 'slow', slow)
    monkeypatch.setattr(RunStore, 'MIGRATIONS', migrations.CATENA + (extra,))
    # Each replica gets its own connection, opened here one at a time: opening switches a
    # 0.8 file to WAL, and SQLite refuses that switch at once ("database is locked",
    # without waiting) while another connection is making it, which would leave the
    # other threads waiting at the barrier for good. What's under test is apply().
    with migrations.using_mode('off'):
        stores = [RunStore(path) for _ in range(4)]
    errors, barrier = [], threading.Barrier(len(stores), timeout=30)

    def replica(store):
        try:
            barrier.wait()                           # all four apply at the same moment
            migrations.apply(store)
        except Exception as e:                       # pragma: no cover (the failure)
            errors.append(e)
    threads = [threading.Thread(target=replica, args=(s,)) for s in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), 'a replica is still waiting'
    assert errors == []
    assert len(calls) == 1
    assert versions(RunStore(path)) == [('catena', 4), ('catena', 5), ('catena', 6), ('catena', 7),
                                     ('test', 1)]


@pytest.mark.sqlite_only
def test_a_newer_catenas_migrations_are_listed_not_undone(tmp_path):
    store = RunStore(tmp_path / 's.db')
    migrations.apply(store, [Migration('catena', 99, 'from the future', lambda s: None)])
    rows = migrations.status(RunStore(tmp_path / 's.db'))
    assert [(r['version'], bool(r.get('unknown'))) for r in rows] == \
        [(4, False), (5, False), (6, False), (7, False), (99, True)]


@pytest.mark.sqlite_only
def test_catena_migrate_command(tmp_path, monkeypatch, capsys):
    from catena.__main__ import main
    store_08(tmp_path / 'old.db')
    monkeypatch.setenv('CATENA_STORE', str(tmp_path / 'old.db'))
    monkeypatch.setenv('CATENA_MIGRATE', 'check')      # the command ignores it
    assert main(['migrate', '--check']) == 1
    assert 'catena 5 (organisation id)' in capsys.readouterr().out
    assert main(['migrate', '--status']) == 0
    assert 'pending' in capsys.readouterr().out
    assert main(['migrate']) == 0
    out = capsys.readouterr().out
    assert 'applied catena 4' in out and 'applied catena 5' in out
    assert main(['migrate', '--check']) == 0
    assert 'up to date' in capsys.readouterr().out
    assert open_store().get_run('r08')                 # check mode opens it now


def test_the_store_in_use_is_up_to_date():
    """On SQLite, or on Postgres in CI with catena-enterprise's store."""
    store = open_store()
    assert [m for m in migrations.pending(store) if m.component == 'catena'] == []
    for table in ORG_TABLES:
        assert 'org_id' in store._columns(table), table
    store.add_run({'run_id': 'org1', 'submitted': 1})
    assert store._q("SELECT org_id FROM runs WHERE run_id=?", ('org1',)).fetchone()['org_id'] \
        == DEFAULT_ORG


def test_the_runs_list_reads_the_newest_runs_by_index(tmp_path):
    # E6: the list read every run and every job before keeping the newest (1.4 s at
    # 100,000 runs on SQLite). With migration 6 it starts from the index on submitted.
    store = RunStore(tmp_path / 'idx.db')
    for i in range(30):
        store.add_run({'run_id': f'r{i:02d}', 'submitted': i, 'owner': 'alice' if i % 2 else 'bob',
                       'jobs': [{'name': 'a'}, {'name': 'b'}]})
        store.record_state(f'r{i:02d}', 'a', 'COMPLETED')
    rows = store.list_runs(3)
    assert [r['run_id'] for r in rows] == ['r29', 'r28', 'r27']
    assert rows[0]['job_count'] == 2 and rows[0]['completed'] == 1
    assert [r['run_id'] for r in store.list_runs(2, owner='bob')] == ['r28', 'r26']
    if store.dialect == 'sqlite':
        plan = ' '.join(str(dict(r).get('detail')) for r in store._q(
            'EXPLAIN QUERY PLAN ' + store.list_runs_sql(), [3]))
        assert 'SCAN runs USING INDEX runs_submitted' in plan      # newest first, then stop
