# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Webhook notifications when a run ends.

A manifest lists webhooks under `notify:`. They are stored with the run (URLs as
written, `${VAR}` and all, so secrets never reach the run store) and sent once, by
whichever catena process sees the run end: `catena run --wait`, `catena status`,
the monitor, or `catena serve`, which also watches unfinished runs that have
webhooks (`RunWatcher`). `${VAR}` is filled in from that process's environment.

Sending never fails the run: each attempt is recorded as a `notified` or
`notify_failed` event with the webhook's host, never its full URL.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from loguru import logger

VAR = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}')
OUTCOME = {'COMPLETED': 'completed', 'FAILED': 'failed', 'CANCELLED': 'cancelled'}


def expand(url: str) -> str:
    """Replace ${VAR} from the environment; KeyError names a variable that isn't set."""
    def one(m):
        name = m.group(1)
        if name not in os.environ:
            raise KeyError(name)
        return os.environ[name]
    return VAR.sub(one, url)


def _duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return ''
    s = int(seconds)
    if s < 60:
        return f'{s}s'
    if s < 3600:
        return f'{s // 60}m {s % 60:02d}s'
    return f'{s // 3600}h {s % 3600 // 60:02d}m'


def payload(run) -> Dict[str, Any]:
    """Everything about how a run ended, plus a one-line `text` for chat tools."""
    record = run.record
    jobs = {j.name: j.state for j in run.jobs}
    counts: Dict[str, int] = {}
    for state in jobs.values():
        counts[state or 'UNKNOWN'] = counts.get(state or 'UNKNOWN', 0) + 1
    took = (record['finished'] - record['submitted']
            if record.get('finished') and record.get('submitted') else None)
    manifest = os.path.basename(record.get('manifest') or '') or 'pipeline'
    status = record.get('status') or 'UNKNOWN'
    failed = [n for n, s in jobs.items() if s not in ('COMPLETED', 'REUSED', 'SKIPPED')]
    if status == 'COMPLETED':
        detail = f"{counts.get('COMPLETED', 0)} job(s) completed"
    elif failed:
        detail = ', '.join(f'{n} {(jobs[n] or "unknown").lower()}' for n in failed)
    else:
        detail = status.lower()
    took_text = f' in {_duration(took)}' if took is not None else ''
    text = f"catena: {manifest} run {run.run_id} {status}{took_text} ({detail})"
    return {
        'event': 'run_finished', 'run_id': run.run_id, 'status': status,
        'manifest': record.get('manifest'), 'cluster': record.get('cluster_profile'),
        'owner': record.get('owner'), 'parent_run': record.get('parent_run'),
        'submitted': record.get('submitted'), 'finished': record.get('finished'),
        'duration_seconds': took, 'jobs': jobs, 'counts': counts, 'text': text,
    }


def body(fmt: str, data: Dict[str, Any]) -> Dict[str, Any]:
    if fmt == 'slack':
        return {'text': data['text']}
    if fmt == 'discord':
        return {'content': data['text']}
    return data


def send(run, specs: Optional[List[Dict[str, Any]]] = None, tries: int = 2,
         timeout: float = 10.0) -> List[Dict[str, Any]]:
    """
    POST the run's ending to each webhook whose `on` includes it. Returns one result
    per webhook tried: {host, ok, status or error}. Never raises.
    """
    import requests
    specs = specs if specs is not None else (run.record.get('notify') or [])
    outcome = OUTCOME.get(run.record.get('status') or '')
    results = []
    if not specs or outcome is None:
        return results
    data = payload(run)
    for spec in specs:
        if outcome not in (spec.get('on') or list(OUTCOME.values())):
            continue
        raw = spec.get('url') or ''
        host = urlsplit(raw).hostname or raw.split('/')[0]
        try:
            url = expand(raw)
            host = urlsplit(url).hostname or host
        except KeyError as e:
            result = {'host': host, 'ok': False,
                      'error': f"${{{e.args[0]}}} is not set where catena saw the run end"}
            results.append(result)
            run.store.add_event(run.run_id, None, 'notify_failed', result)
            continue
        result: Dict[str, Any] = {'host': host, 'ok': False}
        for attempt in range(tries):
            try:
                r = requests.post(url, json=body(spec.get('format') or 'json', data),
                                  timeout=timeout)
                result = {'host': host, 'ok': r.ok, 'status': r.status_code}
                if r.ok or r.status_code < 500:
                    break
            except requests.RequestException as e:
                result = {'host': host, 'ok': False, 'error': type(e).__name__}
            if attempt + 1 < tries:
                time.sleep(1)
        results.append(result)
        run.store.add_event(run.run_id, None, 'notified' if result['ok'] else 'notify_failed',
                            result)
        if not result['ok']:
            logger.warning(f"webhook to {host} for run {run.run_id} failed: "
                           f"{result.get('status') or result.get('error')}")
    return results


class RunWatcher(threading.Thread):
    """
    Keeps refreshing unfinished runs that have webhooks, so they're sent even when
    nobody is watching the run. `catena serve` runs one.

    With several replicas sharing a run store, every replica runs a watcher but only
    the one holding the `run-watcher` lease works. The lease is renewed every TICK
    seconds and lasts LEASE_TTL without renewal, whatever `interval` is, so when its
    replica stops another takes over within about LEASE_TTL + TICK seconds (40), even
    with a watcher that looks at runs once a minute or less. (The lease used to last
    three intervals and was only renewed when the runs were looked at: with the
    default of 60 s, a replica killed with the lease left webhooks waiting up to four
    minutes. Test plan E7.) On a team server each run is refreshed as its owner
    (`principal_for`, from the authenticator).
    """

    LEASE = 'run-watcher'
    #: how often the watcher renews or tries to take the lease (at most `interval`)
    TICK = 10.0
    #: how long a lease lasts without being renewed (at least three ticks)
    LEASE_TTL = 30.0

    def __init__(self, interval: float = 60.0, store=None, principal_for=None):
        super().__init__(name='catena-run-watcher', daemon=True)
        import os
        import socket
        import uuid
        self.interval = interval
        self.store = store
        self.principal_for = principal_for
        self.holder = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._renewed = 0.0

    @property
    def tick(self) -> float:
        return min(self.interval, self.TICK) if self.interval > 0 else self.TICK

    @property
    def ttl(self) -> float:
        return max(self.LEASE_TTL, 3 * self.tick)

    def stop(self) -> None:
        self._stop.set()
        try:
            self._store().release_lease(self.LEASE, self.holder)
        except Exception:
            pass

    def _store(self):
        from .store import open_store
        if self.store is None:
            self.store = open_store()
        return self.store

    def renew(self) -> bool:
        """Take or keep the lease. True while this watcher holds it."""
        held = self._store().take_lease(self.LEASE, self.holder, ttl=self.ttl)
        if held:
            self._renewed = time.monotonic()
        return held

    def check(self) -> int:
        """One pass: refresh each unfinished run with webhooks. Returns how many;
        -1 when another replica holds the lease."""
        from .identity import acting_as
        from .runs import Run
        store = self._store()
        if not self.renew():
            return -1
        checked = 0
        for run_id in store.unfinished_with_notify():
            # a long pass keeps the lease, so another replica doesn't start one too
            if time.monotonic() - self._renewed >= self.tick and not self.renew():
                return checked
            try:
                run = Run.load(run_id, store=store)
                owner = run.record.get('owner')
                who = self.principal_for(owner) if (self.principal_for and owner) else None
                with acting_as(who):
                    run.refresh(events=False)
                checked += 1
            except Exception as e:                 # keep watching the others
                logger.debug(f"watching {run_id}: {e}")
        return checked

    def run(self) -> None:
        """Look at the lease every tick; look at the runs every interval, and at once
        on taking the lease over (the replica that held it may have stopped mid-pass)."""
        last_pass, holding = 0.0, False
        while not self._stop.wait(self.tick):
            try:
                held = self.renew()
            except Exception as e:                 # the store is away: try next tick
                logger.debug(f"run watcher: {e}")
                continue
            if held and (not holding or time.monotonic() - last_pass >= self.interval):
                self.check()
                last_pass = time.monotonic()
            holding = held
