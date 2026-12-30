# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Versioned migrations of the run store's schema.

Until 0.9 catena made its tables on every start (`CREATE TABLE IF NOT EXISTS`, then
any column a newer release added). That can't say which release a database is at,
and gives a team server nothing to run before a rolling upgrade. Now each change to
the schema is a numbered migration, and the store records the ones it has applied
in `schema_migrations`:

    component  version  name                            applied
    catena     4        tables made before migrations   1767000000.0
    catena     5        organisation id                 1767000000.1

`component` keeps the numbers of catena and of plug-ins apart: catena-enterprise
adds its own tables as component `enterprise`, numbered from 1, without either
project having to know the other's next number.

When migrations run (CATENA_MIGRATE):

    auto   the default: a store applies what is pending when it is opened. A single
           server, Docker Compose and systemd need nothing else.
    check  a store that is behind refuses to open and says to run `catena migrate`.
           For replicas on Kubernetes, where a Job runs `catena migrate` before the
           new version rolls out (a Helm pre-upgrade hook).
    off    the store doesn't look; `catena migrate` itself opens the store this way.

Rules for writing one, so a rolling upgrade works (old and new replicas on one
schema for a while):

  * Additive only: new tables, new columns with a default, new indexes. The release
    before still runs on the migrated schema, since it never names what it doesn't
    know. Dropping or renaming waits until no release in use reads the old shape.
  * Idempotent: a migration checks before it changes anything (IF NOT EXISTS, or the
    column list), so running it on a database that already has the change is safe.
    Databases made before migrations existed are brought in this way.
  * Portable: SQL that SQLite and Postgres both run, or a branch on `store.dialect`.

Each migration runs in one transaction, together with the row that records it, and
under a lock (SQLite: `BEGIN IMMEDIATE`; Postgres: an advisory lock), so replicas
starting at once apply it once: the second waits, then sees it applied and skips it.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

if TYPE_CHECKING:                                   # only for type hints; no import cycle
    from .store import RunStore

# The organisation of every row on a self-hosted server. A hosted, multi-tenant catena
# (2.0) gives each customer its own; until then there is one, and rows written by code
# that doesn't name one (including 0.8 replicas during an upgrade) get this by default.
DEFAULT_ORG = 'default'

# Tables that hold an organisation's data and so carry `org_id`. Not included: `meta`,
# `schema_migrations` (the database's own bookkeeping) and `leases` (which replica does
# the server's background work), which belong to the server, not to an organisation.
ORG_TABLES = ('runs', 'jobs', 'events', 'sessions', 'clusters', 'audit',
              'cluster_overrides')      # tuning (catena 7) is made with its org_id

MODES = ('auto', 'check', 'off')

# the Postgres advisory lock migrations hold (any fixed 64-bit number; this is "catena"
# in ASCII), so only one replica applies a migration at a time
LOCK_ID = 0x636174656E61

TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    component  TEXT NOT NULL,
    version    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    applied    DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (component, version)
)"""


@dataclass(frozen=True)
class Migration:
    """One change to the schema. `up(store)` makes it with the store's connection, inside
    the transaction `apply()` opens; it must be idempotent and additive (see above)."""
    component: str
    version: int
    name: str
    up: Callable[["RunStore"], None]

    @property
    def key(self) -> Tuple[str, int]:
        return (self.component, self.version)

    def __str__(self) -> str:
        return f'{self.component} {self.version} ({self.name})'


class SchemaOutOfDate(RuntimeError):
    """The run store needs migrations this process won't apply (CATENA_MIGRATE=check)."""


# ---------- catena's own migrations ----------

def _tables_before_migrations(store: "RunStore") -> None:
    """Everything up to 0.8 (schema 4): the store's tables, the tables added since 0.7
    and the columns added since schema 1. On a new database this creates them; on one
    made by an earlier release it adds whatever is missing, as `_setup()` used to."""
    from .store import ADDED_COLUMNS, ADDED_TABLES
    for statement in (store.SCHEMA + ';' + ADDED_TABLES).split(';'):
        if statement.strip():
            store._db.execute(statement)
    for table, column, kind in ADDED_COLUMNS:
        if column not in store._columns(table):
            # quoted: `array` is a reserved word in Postgres
            store._db.execute(f'ALTER TABLE {table} ADD COLUMN "{column}" {kind}')


def add_org_id(store: "RunStore", tables: Sequence[str]) -> None:
    """Give each table an `org_id` column. NOT NULL with a default: existing rows, and
    rows inserted by code that doesn't name it, belong to DEFAULT_ORG. On Postgres 11+
    adding a column with a constant default doesn't rewrite the table, so this is quick
    even on a large `events` table. Plug-ins use it for their own tables too.

    Keys are left as they are: with one organisation a run id or a cluster name is
    unique anyway. 2.0, with several, widens them to include org_id."""
    for table in tables:
        if 'org_id' not in store._columns(table):
            store._db.execute(f"ALTER TABLE {table} ADD COLUMN org_id TEXT NOT NULL "
                              f"DEFAULT '{DEFAULT_ORG}'")


def _index_runs_by_time(store: "RunStore") -> None:
    """The runs list, a user's runs and `--from-run latest` all want the newest runs
    first: index runs by submission time, alone, by owner and by manifest. Without
    them every list read the whole table (test plan E6)."""
    for name, cols in (('runs_submitted', 'submitted'), ('runs_owner_submitted', 'owner, submitted'),
                       ('runs_manifest_submitted', 'manifest, submitted')):
        store._db.execute(f'CREATE INDEX IF NOT EXISTS {name} ON runs ({cols})')


TUNING = """
CREATE TABLE IF NOT EXISTS tuning (
    pipeline    TEXT NOT NULL,
    job         TEXT NOT NULL,
    owner       TEXT NOT NULL DEFAULT '',
    overrides   TEXT,
    paused      INTEGER NOT NULL DEFAULT 0,
    reason      TEXT,
    updated     DOUBLE PRECISION,
    updated_by  TEXT,
    org_id      TEXT NOT NULL DEFAULT 'default',
    PRIMARY KEY (pipeline, job, owner)
)"""


def _insights(store: "RunStore") -> None:
    """Insights (0.9, catena.insights):

    runs.pipeline   what a pipeline's runs have in common: the manifest's `name:`, else
                    its path (a manifest sent as text: its project folder). Runs made
                    before this migration get their manifest's path.
    runs.optimize   the manifest's `optimize:` settings when the run was submitted
    jobs.code       a hash of what the job runs (script, command, arguments, container,
                    modules, environment), so a changed job starts a new history
    jobs.requested  CPUs, memory, time limit and partition catena asked for, and which
                    of them `optimize` changed (and from what)
    tuning          per pipeline, job and owner: values applied on top of the manifest
                    at submit, and whether `auto` is paused for the job (after a
                    failure that followed a change)
    """
    for table, column in (('runs', 'pipeline'), ('runs', 'optimize'), ('jobs', 'code'),
                          ('jobs', 'requested')):
        if column not in store._columns(table):
            store._db.execute(f'ALTER TABLE {table} ADD COLUMN "{column}" TEXT')
    store._db.execute("UPDATE runs SET pipeline = manifest WHERE pipeline IS NULL")
    store._db.execute('CREATE INDEX IF NOT EXISTS runs_pipeline_submitted '
                      'ON runs (pipeline, submitted)')
    store._db.execute(TUNING)


# Numbered on from the schema versions catena kept in `meta` before 0.9 (1 to 4), so
# version 4 means the same thing in both places.
CATENA: Tuple[Migration, ...] = (
    Migration('catena', 4, 'tables made before migrations', _tables_before_migrations),
    Migration('catena', 5, 'organisation id', lambda s: add_org_id(s, ORG_TABLES)),
    Migration('catena', 6, 'index runs by time', _index_runs_by_time),
    Migration('catena', 7, 'insights', _insights),
)


# ---------- applying them ----------

# set by using_mode(); a context variable, so one thread's override doesn't leak to another
_forced: ContextVar[Optional[str]] = ContextVar('catena_migrate_mode', default=None)


def mode() -> str:
    """auto, check or off: from using_mode() if set, else $CATENA_MIGRATE (default auto)."""
    value = (_forced.get() or os.environ.get('CATENA_MIGRATE') or 'auto').strip().lower()
    if value not in MODES:
        raise ValueError(f"CATENA_MIGRATE={value!r}: use one of {', '.join(MODES)}")
    return value


@contextmanager
def using_mode(value: str) -> Iterator[None]:
    """Open stores in this mode for a while, whatever $CATENA_MIGRATE says (`catena
    migrate` opens the store with 'off' and then applies the migrations itself)."""
    token = _forced.set(value)
    try:
        yield
    finally:
        _forced.reset(token)


def _ensure_table(store: "RunStore") -> None:
    """Create schema_migrations if it isn't there, under the migration lock, so two
    processes creating it at once don't collide (Postgres can fail that race)."""
    if store._has_table('schema_migrations'):
        return
    with store._migration_tx():
        store._db.execute(TABLE)


def applied(store: "RunStore") -> Dict[Tuple[str, int], Dict]:
    """(component, version) -> its row, for every migration the database has applied.
    Empty for a database made before migrations (it has no schema_migrations yet)."""
    if not store._has_table('schema_migrations'):
        return {}
    rows = store._q("SELECT component, version, name, applied FROM schema_migrations")
    return {(r['component'], int(r['version'])): dict(r) for r in rows}


def pending(store: "RunStore",
            migrations: Optional[Sequence[Migration]] = None) -> List[Migration]:
    """The store's migrations (or these) not yet applied, in the order they run."""
    done = applied(store)
    return [m for m in (store.MIGRATIONS if migrations is None else migrations)
            if m.key not in done]


def apply(store: "RunStore",
          migrations: Optional[Sequence[Migration]] = None) -> List[Migration]:
    """Apply what is pending, in order; returns the migrations this call ran. Safe to call
    from several processes at once: each migration is applied by exactly one."""
    todo = pending(store, migrations)             # one cheap read when nothing is pending
    if not todo:
        return []
    _ensure_table(store)
    ran = []
    for m in todo:
        with store._migration_tx() as db:
            # under the lock now: another process may have applied it since we looked
            if db._q("SELECT 1 FROM schema_migrations WHERE component=? AND version=?",
                     m.key).fetchone():
                continue
            m.up(db)
            db._q("INSERT INTO schema_migrations (component, version, name, applied) "
                  "VALUES (?,?,?,?)", (m.component, m.version, m.name, time.time()))
            if m.component == 'catena':
                # meta's schema number, as before 0.9, for anything that reads it. The
                # record is schema_migrations: a 0.8 replica restarting mid-upgrade writes 4
                db._q("DELETE FROM meta WHERE key='schema'")
                db._q("INSERT INTO meta (key, value) VALUES ('schema', ?)", (str(m.version),))
        ran.append(m)
    return ran


def on_open(store: "RunStore") -> None:
    """What a store does with its migrations when it is opened, by mode()."""
    how = mode()
    if how == 'auto':
        apply(store)
    elif how == 'check':
        todo = pending(store)
        if todo:
            raise SchemaOutOfDate(
                f"the run store needs {len(todo)} migration(s) this catena won't apply "
                f"(CATENA_MIGRATE=check): {', '.join(map(str, todo))}. "
                f"Run `catena migrate` first, then start catena again")


def status(store: "RunStore") -> List[Dict]:
    """Every migration this store knows, applied or not, then any the database has that
    it doesn't (a plug-in's, or a newer release's), marked `unknown`:
    [{component, version, name, applied}], `applied` a time, or None while pending."""
    done = applied(store)
    rows = [{'component': m.component, 'version': m.version, 'name': m.name,
             'applied': (done.get(m.key) or {}).get('applied')} for m in store.MIGRATIONS]
    known = {m.key for m in store.MIGRATIONS}
    rows += [{**row, 'unknown': True} for key, row in sorted(done.items()) if key not in known]
    return rows
