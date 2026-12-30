# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Runs as the job monitor sees them: states, events, job details, resource
use and logs, all from the run store, refreshed from the cluster on demand.

    run = Run.load('latest')
    run.refresh()                     # poll the cluster, record what changed
    run.events()                      # full history
    run.timeline()                    # one row per job: queued, ran, exit, usage
    run.job('clean').details()        # JobDetails
    run.job('clean').logs()           # stdout text ('err' for stderr)
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, List, Optional

from loguru import logger

from . import insights
from .executors import (FINAL_STATES, SUCCESS_STATES, JobDetails, Usage, executor_for,
                        expand_log_path)
from .store import RunStore, open_store


# run id -> when adopt_tagged last asked Slurm (it costs a query)
_ADOPT_ASKED: Dict[str, float] = {}


class RunNotFound(LookupError):
    pass


class RunJob:

    def __init__(self, run: 'Run', row: Dict[str, Any]):
        self.run = run
        self.row = row

    @property
    def name(self) -> str:
        return self.row['name']

    @property
    def jobid(self):
        return self.row.get('jobid')

    @property
    def state(self) -> Optional[str]:
        return self.row.get('state')

    @property
    def depends_on(self) -> Dict[str, List[str]]:
        return self.row.get('depends_on') or {}

    @property
    def array(self) -> Optional[Dict[str, Any]]:
        """A job array's size and parameters: {count, slurm, params}, else None."""
        return self.row.get('array')

    @property
    def tasks(self) -> Optional[List[Dict[str, Any]]]:
        """A job array's tasks as last seen: [{index, state, exit_code}], else None."""
        return self.row.get('tasks')

    def task_counts(self) -> Optional[Dict[str, int]]:
        """{state: number of tasks} for a job array, else None."""
        if not self.array:
            return None
        out: Dict[str, int] = {}
        for t in self.tasks or []:
            out[t.get('state') or 'UNKNOWN'] = out.get(t.get('state') or 'UNKNOWN', 0) + 1
        missing = self.array.get('count', 0) - sum(out.values())
        if missing > 0:
            out['PENDING'] = out.get('PENDING', 0) + missing
        return out

    @property
    def reused_from(self) -> Optional[str]:
        """The run whose outputs this job reuses (state REUSED), else None."""
        return self.row.get('reused_from')

    def stored_details(self) -> Optional[JobDetails]:
        data = self.row.get('details')
        return JobDetails.from_dict(data) if data else None

    def details(self, refresh: bool = True) -> Optional[JobDetails]:
        """Stored details of a finished job, else what the cluster says now."""
        stored = self.stored_details()
        if stored is not None or not refresh or self.jobid is None:
            return stored
        try:
            return self.run.executor.details(self.jobid)
        except Exception as e:                     # monitor, don't crash
            logger.debug(f"details of {self.name}: {e}")
            return None

    def array_tasks(self) -> Optional[List[Dict[str, Any]]]:
        """A job array's tasks ({index, state, exit_code, ...}), else None."""
        d = self.details()
        return d.array_tasks if d else None

    def log_path(self, stream: str = 'out', task: Optional[int] = None) -> Optional[str]:
        """
        Where the job's stdout ('out') or stderr ('err') is. For a job array, the
        log of `task`; by default the first task that failed, else the first task.
        """
        d = self.details(refresh=False) or self.details()
        path = getattr(d, 'stdout' if stream == 'out' else 'stderr', None) if d else None
        if not path:
            template = self.row.get('stdout' if stream == 'out' else 'stderr')
            path = expand_log_path(template, self.jobid, self.name, array_job=self.jobid)
        if path and '%a' in path:
            tasks = (d.array_tasks if d else None) or []
            if task is None:
                failed = [t['index'] for t in tasks if t.get('exit_code')]
                task = failed[0] if failed else (tasks[0]['index'] if tasks else 0)
            path = expand_log_path(path, task=task)
        elif task is not None:
            raise KeyError(f"{self.name} is not a job array: leave out the task")
        return path

    def logs(self, stream: str = 'out', task: Optional[int] = None) -> Optional[str]:
        path = self.log_path(stream, task)
        if not path:
            return None
        return self.run.files.read(path)

    def metrics(self, task: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        The job driver's resource samples, oldest first: ts, cpu (% of one core),
        rss_mb, procs, and gpu / gpu_mem_mb / gpu_mem_total_mb when there are GPUs.
        A job array's samples carry `array_task`; give `task` for one task's.
        Empty until the job runs (or if the files can't be read from here).
        """
        path = f"{self.run.record['lux_root'].rstrip('/')}/{self.run.run_id}/_catena/metrics/{self.name}.jsonl"
        try:
            text = self.run.files.read(path) or ''
        except Exception as e:
            logger.debug(f"metrics of {self.name}: {e}")
            return []
        out = []
        for line in text.splitlines():
            try:
                sample = json.loads(line)
            except ValueError:
                continue                      # a line being written right now
            if task is None or sample.get('array_task') == task:
                out.append(sample)
        return out

    def allocation(self) -> Dict[str, Any]:
        """CPUs and memory the job got, from its driver's 'started' event or its details."""
        for e in self.run.events(self.name):
            if e['kind'] == 'started' and e['source'] == 'driver':
                return {'cpus': e['data'].get('cpus'), 'mem_mb': e['data'].get('mem_mb'),
                        'host': e['data'].get('host')}
        d = self.stored_details()
        return {'cpus': d.cpus if d else None, 'mem_mb': d.memory_mb if d else None,
                'host': d.nodes if d else None}

    def follow(self, stream: str = 'out', poll: float = 2.0,
               task: Optional[int] = None, start: int = 0) -> Iterator[str]:
        """Log text as it arrives, until the job has finished; from character `start`."""
        path = self.log_path(stream, task)

        def finished():
            self.run.refresh()
            return self.run.job(self.name).state in FINAL_STATES
        return self.run.files.follow(path, poll=poll, stop=finished, start=start)


class Run:

    def __init__(self, record: Dict[str, Any], store: RunStore):
        self.record = record
        self.store = store
        self._executor = None
        self._files = None

    # ---------- loading ----------

    @classmethod
    def load(cls, run: str, store: Optional[RunStore] = None) -> 'Run':
        """A run by id, unambiguous id prefix, or 'latest'."""
        store = store or open_store()
        run_id = store.find_run(run)
        record = store.get_run(run_id) if run_id else None
        if record is None:
            raise RunNotFound(f"no recorded run {run!r} (store: {store.path})")
        return cls(record, store)

    def reload(self) -> 'Run':
        self.record = self.store.get_run(self.run_id)
        return self

    @property
    def run_id(self) -> str:
        return self.record['run_id']

    @property
    def status(self) -> str:
        return self.record.get('status') or 'RUNNING'

    @property
    def jobs(self) -> List[RunJob]:
        return [RunJob(self, row) for row in self.record['jobs']]

    def job(self, name: str) -> RunJob:
        for j in self.jobs:
            if j.name == name:
                return j
        raise KeyError(f"run {self.run_id} has no job {name!r} "
                       f"(jobs: {', '.join(j.name for j in self.jobs)})")

    @property
    def executor(self):
        if self._executor is None:
            self._executor = executor_for(self.record['profile'])
        return self._executor

    @property
    def files(self):
        if self._files is None:
            from .lib.files import files_for
            from .lib.slurmrest import load_profile
            profile = self.record['profile']
            self._files = files_for(profile.split('@')[0], load_profile(profile),
                                    bool(self.record.get('remote')),
                                    owner=self.record.get('owner'))
        return self._files

    # ---------- refreshing ----------

    @property
    def done(self) -> bool:
        return all(j.state in FINAL_STATES for j in self.jobs if j.jobid is not None)

    def adopt_tagged(self, force: bool = False) -> int:
        """Record the ids of jobs Slurm accepted that the run store doesn't know: a
        `catena run` killed between Slurm's answer and recording it leaves a job running
        that no run knows about (test plan E1). Slurm has each job's tag in its comment
        (catena:<run>:<job>), so one query finds them. Returns how many it found.

        `refresh()` asks at most once a minute per run, and only while jobs lack an id;
        `force` asks now (before a retry)."""
        from .lib.slurmrest import tag_for
        unknown = [j for j in self.jobs if j.jobid is None
                   and j.state not in ('REUSED', 'SKIPPED')]
        if not unknown:
            return 0
        now = time.time()
        if not force and now - _ADOPT_ASKED.get(self.run_id, 0) < 60:
            return 0
        _ADOPT_ASKED[self.run_id] = now
        try:
            tagged = self.executor.find_tagged(tag_for(self.run_id, ''))
        except Exception as e:
            logger.debug(f"couldn't look for {self.run_id}'s jobs by tag: {e}")
            return 0
        found = 0
        for j in unknown:
            if j.name in tagged:
                self.store.set_job_id(self.run_id, j.name, tagged[j.name])
                logger.warning(f"{j.name} of {self.run_id} was submitted as {tagged[j.name]} "
                               "but not recorded: found it by its tag")
                found += 1
        if found:
            self.reload()
        return found

    def refresh(self, events: bool = True) -> Dict[str, Optional[str]]:
        """
        Poll the cluster once and record what changed: states, details of jobs
        that just finished, resource use once accounting has it, and the job
        driver's events. Children of a failed afterok parent are cancelled and
        marked SKIPPED (Slurm would leave them pending forever).
        """
        if self.status in ('RUNNING', 'UNKNOWN'):
            self.adopt_tagged()
        states = {j.name: j.state for j in self.jobs}
        # one request for every unfinished job, not one per job (test plan E2)
        asking = [j.jobid for j in self.jobs
                  if j.jobid is not None and j.state not in FINAL_STATES and not j.array]
        live: Dict[str, Optional[str]] = {}
        if asking:
            try:
                live = self.executor.states(asking)
            except Exception as e:
                logger.debug(f"states of {self.run_id}: {e}")
        for job in self.jobs:
            if job.jobid is None:
                continue
            if job.state not in FINAL_STATES:
                parents = job.depends_on.get('afterok', [])
                if any(states.get(p) in FINAL_STATES - SUCCESS_STATES for p in parents):
                    try:
                        self.executor.cancel(job.jobid)
                    except Exception as e:
                        logger.debug(f"cancel {job.name}: {e}")
                    new = 'SKIPPED'
                elif job.array:
                    # a job array: its tasks' states, and one state for the whole array
                    d = None
                    try:
                        d = self.executor.details(job.jobid)
                    except Exception as e:
                        logger.debug(f"tasks of {job.name}: {e}")
                    if d is not None and d.array_tasks:
                        self.store.set_tasks(self.run_id, job.name, d.array_tasks)
                    new = d.state if d is not None and d.state else self.executor.state(job.jobid)
                elif str(job.jobid) in live:
                    new = live[str(job.jobid)]
                else:
                    new = self.executor.state(job.jobid)
                if self.store.record_state(self.run_id, job.name, new):
                    logger.debug(f"{job.name}: {job.state} → {new}")
                states[job.name] = new
            if states[job.name] in FINAL_STATES:
                self._capture(job, states[job.name])
                if states[job.name] in insights.FAILED_FOR:
                    # out of memory or time after `optimize` changed that request:
                    # pause tuning for the job (cheap when nothing was tuned)
                    try:
                        insights.after_final(self, job, states[job.name])
                    except Exception as e:
                        logger.warning(f"insights: {job.name}: {e}")
        self.reload()
        if self.done and self.status in ('RUNNING', 'UNKNOWN'):
            ok = all(j.state == 'COMPLETED' for j in self.jobs if j.jobid is not None)
            self._finish('COMPLETED' if ok else 'FAILED')
        if events:
            self.sync_driver_events()
        return {j.name: j.state for j in self.jobs}

    def _capture(self, job: RunJob, state: str) -> None:
        """Keep a finished job's details and, when accounting has them, its usage."""
        stored = job.stored_details()
        if stored is not None and stored.usage is not None:
            return
        # accounting lags a few seconds behind; stop asking 5 minutes after the
        # end (clusters without slurmdbd never answer)
        if (stored is not None and stored.end_time
                and time.time() - stored.end_time > 300):
            return
        if state == 'SKIPPED' and stored is None:
            self.store.set_details(self.run_id, job.name,
                                   JobDetails(job_id=job.jobid, name=job.name,
                                              state='SKIPPED').to_dict())
            return
        try:
            live = stored or self.executor.details(job.jobid)
            acct = self.executor.accounting(job.jobid)
        except Exception as e:
            logger.debug(f"details of {job.name}: {e}")
            return
        merged = live or acct
        if merged is None:
            return
        if acct is not None and live is not None:
            merged.usage = acct.usage
            merged.stdout = merged.stdout or acct.stdout
            merged.stderr = merged.stderr or acct.stderr
        if merged.state not in FINAL_STATES:
            merged.state = state
        self.store.set_details(self.run_id, job.name, merged.to_dict())
        if merged.array_tasks:
            self.store.set_tasks(self.run_id, job.name, merged.array_tasks)
        if stored is None:
            self.store.add_event(self.run_id, job.name, 'details',
                                 {'exit_code': merged.exit_code, 'nodes': merged.nodes,
                                  'source': merged.source})

    def cancel(self) -> List[str]:
        """
        Cancel every job of the run that hasn't finished: running, pending, and jobs
        still waiting on a parent. Returns the names cancelled. The run ends as
        CANCELLED once nothing is left running.
        """
        self.refresh(events=False)
        cancelled = []
        for job in self.jobs:
            if job.jobid is None or job.state in FINAL_STATES:
                continue
            self.executor.cancel(job.jobid)
            self.store.record_state(self.run_id, job.name, 'CANCELLED')
            cancelled.append(job.name)
        self.store.add_event(self.run_id, None, 'run_cancelled', {'jobs': cancelled})
        self.reload()
        if self.done and self.status in ('RUNNING', 'UNKNOWN'):
            self._finish('CANCELLED')
        return cancelled

    def _finish(self, status: str) -> None:
        """Record the run's end and, the first time it's seen, send its webhooks."""
        first = self.store.finish_run(self.run_id, status)
        self.reload()
        if first and self.record.get('notify'):
            from .notify import send
            send(self)

    def wait(self, poll: float = 10.0, callback=None) -> Dict[str, Optional[str]]:
        while True:
            states = self.refresh()
            if callback:
                callback(self)
            if self.done:
                return states
            time.sleep(poll)

    # ---------- driver events ----------

    @property
    def events_folder(self) -> str:
        return f"{self.record['lux_root'].rstrip('/')}/{self.run_id}/_catena/events"

    def sync_driver_events(self) -> int:
        """Read the job driver's events (one JSON line each) into the store."""
        try:
            paths = self.files.list(self.events_folder, '.jsonl')
        except Exception as e:
            logger.debug(f"driver events not readable: {e}")
            return 0
        added = 0
        for path in paths:
            job = path.rsplit('/', 1)[-1][:-len('.jsonl')]
            try:
                text = self.files.read(path) or ''
            except Exception as e:
                logger.debug(f"{path}: {e}")
                continue
            for line in text.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                ts = float(event.pop('ts', 0) or 0)
                kind = event.pop('kind', 'driver')
                added += self.store.add_event(self.run_id, job, kind, event, ts=ts,
                                              source='driver')
        return added

    # ---------- reading ----------

    def events(self, job: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.store.events(self.run_id, job)

    def timeline(self) -> List[Dict[str, Any]]:
        """One row per job: times, waiting and running time, exit, node, usage."""
        rows = []
        for job in self.jobs:
            d = job.stored_details()
            u = d.usage if d and d.usage else Usage()
            submit = d.submit_time if d else None
            start = d.start_time if d else None
            end = d.end_time if d else None
            rows.append({
                'job': job.name, 'jobid': job.jobid, 'state': job.state,
                'nodes': d.nodes if d else None,
                'submitted': submit, 'started': start, 'ended': end,
                'queued_seconds': (start - submit) if start and submit else None,
                'run_seconds': (end - start) if end and start else None,
                'exit_code': d.exit_code if d else None,
                'cpu_seconds': u.cpu_seconds, 'peak_memory_mb': u.peak_memory_mb,
                'depends_on': job.depends_on,
            })
        return rows
