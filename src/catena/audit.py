# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
The audit log: who did what through `catena serve`, and when.

Every action that changes something is recorded: runs submitted, retried and
cancelled; cluster profiles added, changed and removed; tokens and credentials
stored and removed; users' own cluster settings; and admin-only calls that were
refused. A sign-in plug-in records sign-ins with `record('auth.sign_in', ...)`.

Each entry is a row in the run store (`GET /api/v1/audit`, `catena audit`) and, with
$CATENA_AUDIT_LOG set, also one JSON line appended to that file (`-` for standard
output), which a log shipper (Fluent Bit, Vector, the Splunk forwarder) sends on to
a SIEM. Secrets are never recorded: tokens appear as "stored", not as values.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_lock = threading.Lock()

#: where the current request came from; `catena serve` sets it for each request
request_source: ContextVar[Optional[str]] = ContextVar('catena_audit_source', default=None)

#: what an entry holds, in this order (also the columns of `catena audit`)
FIELDS = ('ts', 'actor', 'action', 'target', 'outcome', 'detail', 'source')


def _actor() -> str:
    from .identity import current
    p = current()
    if p is not None:
        return p.name
    from .lib.credentials import local_user
    return local_user()


def record(action: str, target: Optional[str] = None, outcome: str = 'ok',
           actor: Optional[str] = None, source: Optional[str] = None,
           **detail: Any) -> Dict[str, Any]:
    """
    Record one action. `action` is `area.verb` (runs.submit, clusters.delete…),
    `target` what it acted on (a run id, a cluster name), `outcome` ok or denied
    or failed, `source` where the call came from (the client's address).
    Recording never stops the action: a failure to write is logged and ignored.
    """
    entry = {
        'id': uuid.uuid4().hex,
        'ts': time.time(),
        'actor': actor or _actor(),
        'action': action,
        'target': target,
        'outcome': outcome,
        'detail': {k: v for k, v in detail.items() if v is not None},
        'source': source or request_source.get(),
    }
    try:
        from .store import open_store
        open_store().add_audit(entry)
    except Exception as e:                          # never block the action itself
        logger.warning(f"audit: couldn't record {action}: {e}")
    _ship(entry)
    return entry


def _ship(entry: Dict[str, Any]) -> None:
    dest = os.environ.get('CATENA_AUDIT_LOG')
    if not dest:
        return
    line = json.dumps({k: entry[k] for k in ('id',) + FIELDS}, default=str) + '\n'
    try:
        with _lock:
            if dest == '-':
                sys.stdout.write(line)
                sys.stdout.flush()
            else:
                with open(dest, 'a', encoding='utf-8') as f:
                    f.write(line)
    except OSError as e:
        logger.warning(f"audit: couldn't write {dest}: {e}")


def query(since: Optional[float] = None, until: Optional[float] = None,
          actor: Optional[str] = None, action: Optional[str] = None,
          limit: int = 1000) -> List[Dict[str, Any]]:
    """Entries, newest first. `action` matches a whole action or an area (`runs`)."""
    from .store import open_store
    return open_store().list_audit(since=since, until=until, actor=actor,
                                   action=action, limit=limit)


def jsonl(entries: List[Dict[str, Any]]) -> Iterator[str]:
    """Entries as JSON lines, oldest first, as a SIEM expects them."""
    for e in reversed(entries):
        yield json.dumps(e, default=str) + '\n'


def parse_since(value: Optional[str]) -> Optional[float]:
    """'7d', '12h', '30m', an epoch time or an ISO date -> epoch seconds."""
    if not value:
        return None
    value = value.strip()
    units = {'d': 86400, 'h': 3600, 'm': 60, 's': 1}
    if value[-1:] in units and value[:-1].replace('.', '', 1).isdigit():
        return time.time() - float(value[:-1]) * units[value[-1]]
    try:
        return float(value)
    except ValueError:
        pass
    from datetime import datetime
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        raise ValueError(f"'{value}': use 7d, 12h, 30m, an epoch time or a date like 2026-12-01")
