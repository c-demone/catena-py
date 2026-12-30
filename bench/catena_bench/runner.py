# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""`catena-bench run`: every step of an experiment, every tool, in A, B order.

For each step the runner:

1. checks what the step and each tool need (`requires`): a command on PATH, an
   environment variable, a path. Anything missing is written down as a skip with its
   reason, never silently left out, so `check` can say "no data, because …".
2. makes every setting of the step's matrix (`shape = ["chain:50", "wide:1000"]`).
3. runs `warmup` throw-away repetitions, then `reps` measured ones. Each repetition runs
   every tool once, in the order listed, so a busy controller hits all tools alike
   (booklet section 2: "Interleave").
4. before each run of a pipeline, empties this user's queue and waits for it to be
   empty (section 2: "Empty queue, named"), and stamps a fresh copy of the generated
   pipeline with its own job-name token.
5. times the run and writes one line per measurement to `samples.jsonl` as it happens,
   so a crash or a Ctrl-C loses at most the run in progress.

Two ways of measuring (the step's `measure`):

    wall       the command's own run time, plus its CPU time
    accepted   time from start until Slurm has accepted every job of the pipeline,
               seen in sacct and squeue. This is the plan's "time to the last job
               accepted", and it treats every tool alike, including Snakemake and
               Nextflow, which go on running after they submit. The tool is stopped
               and its jobs cancelled once the count is reached.

E1's fault steps (faults.py), E2's watch steps, E5's complete steps and E4's retry and
snapshot steps (reuse.py) have measures of their own, described where they live.

While a run goes on, a sampler thread writes the scheduler's counters to `sdiag.jsonl`
every minute (Appendix B).
"""
from __future__ import annotations

import itertools
import json
import os
import resource
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import random

from . import api, faults, gen, ha, handoff, probes, reuse, slurm, tuning
from .env import MANIFEST, read_manifest
from .spec import Experiment, SpecError, Step, by_tier, expand

SAMPLES = 'samples.jsonl'
SDIAG = 'sdiag.jsonl'

UNITS = {'wall_s': 's', 'cpu_s': 's', 'accepted_s': 's', 'per_job_ms': 'ms',
         'jobs_seen': 'jobs', 'duplicates': 'jobs', 'missing': 'jobs', 'rpc_total': 'rpcs',
         'rpc_user': 'rpcs', 'exit_code': '', 'submitted_twice': 'jobs', 'recovered': '',
         'needed_retry': '', 'orphans': 'jobs', 'recorded': '', 'answers_dropped': '',
         'rpc_per_min': 'rpcs/min', 'makespan_s': 's', 'complete_s': 's', 'failed': 'tasks',
         'tasks_seen': 'tasks', 'mismatches': 'tasks', 'show_s': 's', 'api_run_s': 's',
         'api_graph_s': 's', 'unneeded_reruns': 'jobs', 'missed_reruns': 'jobs',
         'changed_outputs': 'outputs', 'wrong_outputs': 'outputs', 'first_s': 's',
         'retry_s': 's', 'only_s': 's', 'downstream_s': 's', 'first_ran': 'jobs',
         'retry_ran': 'jobs', 'only_ran': 'jobs', 'downstream_ran': 'jobs', 'jobs': 'jobs',
         'gc_removed_in_use': 'snapshots', 'gc_kept_unused': 'snapshots', 'snapshot_s': 's',
         'files': 'files', 'mb': 'MB', 'archive_mb': 'MB', 'hash_changes': '',
         'refused': '', 'unrefused': '', 'requests': '', 'errors': '', 'achieved_rps': 'req/s',
         'server_rss_mb': 'MB', 'streams_open': 'streams', 'stream_errors': 'streams',
         'missed_events': 'events', 'late_events': 'events', 'ticks_sent': 'events',
         'list_during_streams_p95_ms': 'ms', 'wrong_webhooks': 'runs', 'hook_delay_s': 's',
         'takeover_s': 's', 'takeovers_pending': '', 'not_submitted': 'runs',
         'audit_missing': 'runs', 'missing_events': 'events', 'repeated_events': 'events',
         'reconnects': '', 'replica_stops': '', 'streams_ended': 'streams',
         'unexpected_diffs': 'columns', 'known_diffs': 'columns', 'legs_missing': 'legs',
         'legs': 'legs', 'columns': 'columns', 'run_s': 's', 'write_s': 's', 'seal_s': 's', 'write_mb': 'MB',
         'sealed': '', 'parts_missing': 'parts', 'parts_doubled': 'parts',
         'contract_broken': '', 'undeclared_kept': '',
         'misses': 'values', 'values': 'values', 'error_max': '', 'error_median': '',
         'failures': 'jobs', 'failures_after_tuning': 'jobs', 'below_peak': 'jobs',
         'mem_mbh': 'MB-h', 'over_mem_mbh': 'MB-h', 'over_manifest_mbh': 'MB-h',
         'over_mem_ratio': '', 'core_hours': 'core-h',
         'tuned_jobs': 'jobs', 'paused': 'jobs', 'restored': 'jobs', 'recovered_next': 'jobs',
         'unhandled': 'jobs',
         **{f'{k}_{p}_ms': 'ms' for k in ('list', 'detail', 'timeline', 'events')
            for p in ('p50', 'p95')}}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def check_requires(requires: Iterable[str], values: Dict[str, Any]) -> Optional[str]:
    """None when everything is there, else why not ('sbatch is not on PATH')."""
    for req in requires:
        kind, _, what = req.partition(':')
        what = expand(what, values, strict=False)
        if kind == 'cmd' and shutil.which(what) is None:
            return f'{what} is not on PATH'
        if kind == 'env' and not os.environ.get(what):
            return f'${what} is not set'
        if kind == 'path' and not Path(what).exists():
            return f'{what} does not exist'
        if kind == 'python':
            from importlib.util import find_spec
            if find_spec(what) is None:
                return f"Python can't import {what}"
        if kind not in ('cmd', 'env', 'path', 'python'):
            raise SpecError(f'unknown requirement {req!r}: use cmd:, env:, path: or python:')
    return None


def settings(step: Step, sets: Dict[str, str]) -> List[Dict[str, Any]]:
    """Every combination of the step's matrix. A matrix key given with --set runs only
    that value (so `--shape chain:50` runs one shape, as the lab procedures expect)."""
    matrix = dict(step.matrix)
    for key in list(matrix):
        if key in sets:
            matrix[key] = [v.strip() for v in str(sets[key]).split(',')]
    if not matrix:
        return [{}]
    keys = list(matrix)
    return [dict(zip(keys, combo)) for combo in itertools.product(*(matrix[k] for k in keys))]


@dataclass
class Writer:
    """Appends to samples.jsonl, one JSON object per line, flushed every time."""
    path: Path
    exp: str
    tier: str
    lines: int = 0

    def write(self, record: dict) -> None:
        record = {'exp': self.exp, 'tier': self.tier, 't': now_iso(), **record}
        with open(self.path, 'a') as f:
            f.write(json.dumps(record, sort_keys=True) + '\n')
        self.lines += 1

    def sample(self, step: str, tool: str, setting: dict, rep: int, warmup: bool,
               metrics: Dict[str, Any], token: str = '') -> None:
        for metric, value in metrics.items():
            # a list is several measurements of one run (E5's probes): one line each
            for v in (value if isinstance(value, list) else [value]):
                if v is None:
                    continue
                self.write({'step': step, 'tool': tool, 'setting': setting, 'rep': rep,
                            'warmup': warmup, 'metric': metric, 'value': v,
                            'unit': UNITS.get(metric, ''), 'token': token})

    def skip(self, step: str, tool: Optional[str], setting: dict, reason: str) -> None:
        self.write({'step': step, 'tool': tool, 'setting': setting, 'skip': reason})


class Sampler(threading.Thread):
    """Writes the scheduler's counters to sdiag.jsonl every `every` seconds."""

    def __init__(self, path: Path, every: float):
        super().__init__(daemon=True)
        self.path, self.every = path, every
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            reading = slurm.sdiag()
            if reading is not None:
                with open(self.path, 'a') as f:
                    f.write(json.dumps({'t': now_iso(), **reading}, sort_keys=True) + '\n')
            self.stop.wait(self.every)


def _kill(p: subprocess.Popen) -> None:
    """Stop a tool and everything it started (it runs in its own process group)."""
    if p.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return
        try:
            p.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _next_second() -> None:
    """Sleep to the start of the next second, so sacct's one-second Submit times can tell
    this run's jobs from the last run's."""
    time.sleep(1 - (time.time() % 1) + 0.01)


@dataclass
class Result:
    metrics: Dict[str, Any] = field(default_factory=dict)
    ok: bool = True
    note: str = ''
    tasks: List[dict] = field(default_factory=list)


def run_once(command: str, step: Step, values: Dict[str, Any], log: Path,
             env: Dict[str, str]) -> Result:
    """One run of one tool: start it, measure, stop it, clean up its jobs."""
    res = Result()
    expect = int(values.get('jobs') or 0)
    log.parent.mkdir(parents=True, exist_ok=True)

    if step.measure == 'accepted':
        # the plan starts every run with an empty queue; jobs that aren't the harness's
        # are left alone, and the run is refused instead
        if not slurm.wait_empty(timeout=120):
            res.ok, res.note = False, 'this user still had jobs queued after 2 minutes'
            return res
        _next_second()
    before = slurm.sdiag() if step.sdiag else None
    rusage0 = resource.getrusage(resource.RUSAGE_CHILDREN)

    start, t0 = time.time(), time.monotonic()
    with open(log, 'w') as out:
        out.write(f'$ {command}\n')
        out.flush()
        p = subprocess.Popen(command, shell=True, stdout=out, stderr=subprocess.STDOUT,
                             cwd=values.get('work'), env=env, start_new_session=True,
                             executable='/bin/bash')
        accepted = None
        seen: List[dict] = []
        try:
            if step.measure == 'wall':
                try:
                    p.wait(timeout=step.timeout)
                except subprocess.TimeoutExpired:
                    res.ok, res.note = False, f'timed out after {step.timeout:.0f} s'
            else:
                # Poll Slurm until every job is in. A tool that exits first (sbatch,
                # catena run) counts as done when it exits, if everything is in by then;
                # sacct can trail a submission by a moment, so look a few more times.
                # a thread notes the exact moment the tool exits, so the measurement
                # doesn't depend on how often Slurm is polled
                exit_time: List[float] = []
                threading.Thread(target=lambda: (p.wait(), exit_time.append(time.monotonic())),
                                 daemon=True).start()
                exited_at = None
                while time.monotonic() - t0 < step.timeout:
                    rc = p.poll()
                    if rc is not None and exited_at is None:
                        while not exit_time:             # the waiter is a moment behind
                            time.sleep(0.001)
                        exited_at = exit_time[0]
                    seen = slurm.jobs_since(start)
                    if expect and len(seen) >= expect:
                        accepted = (exited_at or time.monotonic()) - t0
                        break
                    if exited_at is not None and time.monotonic() - exited_at > 10:
                        res.ok = False
                        res.note = f'exited {rc} with {len(seen)} of {expect} jobs accepted'
                        break
                    time.sleep(0.05 if exited_at is not None else 0.1)
                else:
                    res.ok, res.note = False, f'timed out after {step.timeout:.0f} s'
        except KeyboardInterrupt:
            _kill(p)
            if step.measure == 'accepted':
                slurm.cancel([j['id'] for j in slurm.jobs_since(start)])
            raise
        finally:
            wall = time.monotonic() - t0
            _kill(p)
    rusage1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    after = slurm.sdiag() if step.sdiag else None

    m = res.metrics
    m['exit_code'] = p.returncode
    if step.measure == 'wall':
        m['wall_s'] = wall
        if res.ok and p.returncode != 0:
            res.ok, res.note = False, f'exited {p.returncode}'
    else:
        # one more look once the tool is stopped, so a duplicate submitted late counts
        seen = slurm.jobs_since(start) or seen
        names = Counter(j['name'] for j in seen)
        m['jobs_seen'] = len(seen)
        m['duplicates'] = sum(c - 1 for c in names.values() if c > 1)
        m['missing'] = max(expect - len(names), 0) if expect else None
        if accepted is not None:
            m['accepted_s'] = accepted
            m['per_job_ms'] = accepted / expect * 1000
        slurm.cancel([j['id'] for j in seen])
        slurm.wait_empty(timeout=120)
    m['cpu_s'] = ((rusage1.ru_utime - rusage0.ru_utime) + (rusage1.ru_stime - rusage0.ru_stime))
    total, mine = slurm.rpc_delta(before, after)
    m['rpc_total'], m['rpc_user'] = total, mine
    if not res.ok:
        with open(log, 'a') as out:
            out.write(f'\n# catena-bench: {res.note}\n')
    return res


def run_watch(command: str, step: Step, values: Dict[str, Any], log: Path,
              env: Dict[str, str]) -> Result:
    """E2's watch step: start a tool that submits a long pipeline and watches it, wait
    until every job is in, then count slurmctld's requests for `minutes` while only the
    tool is watching. The window starts after submission, so only watching is counted.

    Counts are the scheduler's own (sdiag, all users, every message type except sdiag's
    own REQUEST_STATS_INFO), so nothing else may use the controller meanwhile: the
    harness itself sleeps through the window."""
    res = Result()
    expect = int(values.get('jobs') or 0)
    minutes = float(values.get('minutes') or 10)
    log.parent.mkdir(parents=True, exist_ok=True)
    if not slurm.wait_empty(timeout=120):
        res.ok, res.note = False, 'this user still had jobs queued after 2 minutes'
        return res
    _next_second()
    start, t0 = time.time(), time.monotonic()
    with open(log, 'w') as out:
        out.write(f'$ {command}\n')
        out.flush()
        p = subprocess.Popen(command, shell=True, stdout=out, stderr=subprocess.STDOUT,
                             cwd=values.get('work'), env=env, start_new_session=True,
                             executable='/bin/bash')
        seen: List[dict] = []
        try:
            while time.monotonic() - t0 < step.timeout:
                seen = slurm.jobs_since(start)
                if len(seen) >= expect or p.poll() is not None:
                    break
                time.sleep(0.5)
            if len(seen) < expect:
                res.ok = False
                res.note = f'only {len(seen)} of {expect} jobs were accepted before watching'
            else:
                res.metrics['accepted_s'] = time.monotonic() - t0
                time.sleep(float(values.get('settle') or 5))
                before = slurm.sdiag()
                w0 = time.monotonic()
                time.sleep(minutes * 60)
                after = slurm.sdiag()
                span = (time.monotonic() - w0) / 60
                if p.poll() is not None:
                    res.note = f'the tool exited ({p.returncode}) while it was being watched'
                if before and after:
                    by_type = {k: after['rpc_by_type'].get(k, 0) - before['rpc_by_type'].get(k, 0)
                               for k in after['rpc_by_type']}
                    by_type.pop('REQUEST_STATS_INFO', None)
                    if all(v >= 0 for v in by_type.values()):
                        res.metrics['rpc_per_min'] = sum(by_type.values()) / span
                        busiest = sorted(by_type.items(), key=lambda kv: -kv[1])[:5]
                        res.note = (res.note + '; ' if res.note else '') + 'busiest: ' + \
                            ', '.join(f'{k} {v / span:.1f}/min' for k, v in busiest if v)
                    else:
                        res.note = 'the scheduler\'s counters were reset during the window'
                else:
                    res.note = 'sdiag gave no counters'
        except KeyboardInterrupt:
            _kill(p)
            slurm.cancel([j['id'] for j in slurm.jobs_since(start)])
            raise
        finally:
            _kill(p)
    seen = slurm.jobs_since(start) or seen
    slurm.cancel([j['id'] for j in seen])
    slurm.wait_empty(timeout=120)
    res.metrics['jobs_seen'] = len(seen)
    return res


FINAL = faults.FINAL


def run_complete(command: str, step: Step, values: Dict[str, Any], log: Path,
                 env: Dict[str, str], probe=None) -> Result:
    """E5's run step: submit, then let every task finish, and measure both.

    accepted_s  start until Slurm has every task (squeue -r and sacct, task by task)
    makespan_s  first task started to last task ended (sacct, to the second)
    complete_s  start until every task has ended
    failed      tasks that ended FAILED (the plan fails 1% on purpose)
    `probe(start)`, if given, runs alongside (E5 times catena's commands meanwhile) and
    its metrics are added."""
    res = Result()
    expect = int(values.get('jobs') or 0)
    log.parent.mkdir(parents=True, exist_ok=True)
    if not slurm.wait_empty(timeout=120):
        res.ok, res.note = False, 'this user still had jobs queued after 2 minutes'
        return res
    _next_second()
    start, t0 = time.time(), time.monotonic()
    probe_out: Dict[str, Any] = {}
    stop = threading.Event()
    with open(log, 'w') as out:
        out.write(f'$ {command}\n')
        out.flush()
        p = subprocess.Popen(command, shell=True, stdout=out, stderr=subprocess.STDOUT,
                             cwd=values.get('work'), env=env, start_new_session=True,
                             executable='/bin/bash')
        prober = None
        if probe is not None:
            prober = threading.Thread(target=lambda: probe_out.update(probe(stop)),
                                      daemon=True)
            prober.start()
        tasks: List[dict] = []
        try:
            accepted = None
            while time.monotonic() - t0 < step.timeout:
                tasks = slurm.tasks_since(start)
                if accepted is None and len(tasks) >= expect:
                    accepted = time.monotonic() - t0
                done = [t for t in tasks if t['state'] in FINAL]
                if accepted is not None and len(done) >= expect and slurm.queue_size() == 0:
                    break
                if p.poll() is not None and not tasks and time.monotonic() - t0 > 30:
                    break
                time.sleep(1)
            else:
                res.ok, res.note = False, f'timed out after {step.timeout:.0f} s'
            res.metrics['complete_s'] = time.monotonic() - t0
            if accepted is not None:
                res.metrics['accepted_s'] = accepted
            else:
                res.ok = False
                res.note = res.note or f'only {len(tasks)} of {expect} tasks were accepted'
        except KeyboardInterrupt:
            _kill(p)
            slurm.cancel([t['id'] for t in slurm.tasks_since(start)])
            raise
        finally:
            stop.set()
            if prober is not None:
                prober.join(timeout=60)
            _kill(p)
    time.sleep(2)                        # accounting catches up with the last task
    tasks = slurm.tasks_since(start) or tasks
    starts = [t['start'] for t in tasks if t.get('start')]
    ends = [t['end'] for t in tasks if t.get('end')]
    if starts and ends:
        res.metrics['makespan_s'] = max(ends) - min(starts)
    res.metrics['failed'] = sum(1 for t in tasks if t['state'] == 'FAILED')
    res.metrics['tasks_seen'] = len(tasks)
    res.metrics.update(probe_out)
    slurm.cancel([t['id'] for t in tasks if t['state'] not in FINAL])
    res.tasks = tasks
    return res


class Runner:
    def __init__(self, exp: Experiment, lab: Dict[str, Any], tools: Dict[str, dict],
                 out: Path, sets: Optional[Dict[str, str]] = None, dry_run: bool = False,
                 keep: bool = False, echo=print):
        self.exp, self.lab, self.tools, self.out = exp, lab, tools, Path(out)
        self.sets = dict(sets or {})
        self.dry_run, self.keep, self.echo = dry_run, keep, echo
        self.tier = lab['tier']
        self.writer = Writer(self.out / SAMPLES, exp.id, self.tier)
        self.failures = 0
        self.proxy: Optional[faults.FaultProxy] = None
        self.hashes: Dict[Any, str] = {}      # snapshot steps: the first hash of each tree

    # ── values and commands ─────────────────────────────────────────────────────

    def values(self, step: Step, setting: Dict[str, Any]) -> Dict[str, Any]:
        v = {**self.lab, 'run': str(self.out), 'seed': self.exp.seed,
             'exp': self.exp.id.lower(), 'python': sys.executable}
        v.update({k: by_tier(x, self.tier) for k, x in step.vars.items()})
        v.update(setting)
        if 'shape' in v:
            v['shape_dir'] = gen.folder_name(str(v['shape']))
        v.update(self.sets)
        # a var may be built from others ({jobs} = "{count}"): fill those in now, leaving
        # the per-run values ({token}, {work}, {rep}) for later
        for k, x in list(v.items()):
            if isinstance(x, str) and '{' in x:
                v[k] = expand(x, v, strict=False)
        return v

    def command(self, tool: str, step: Step, values: Dict[str, Any]) -> str:
        spec = self.tools.get(tool)
        if spec is None:
            raise SpecError(f'{tool!r} is not in tools.toml')
        cmd = spec.get(step.action)
        if cmd is None:
            raise SpecError(f'tools.toml: {tool} has no {step.action!r} command')
        return expand(cmd, values, strict=not self.dry_run)

    def env(self, values: Dict[str, Any]) -> Dict[str, str]:
        env = dict(os.environ)
        if values.get('partition'):
            env['CB_PARTITION'] = str(values['partition'])
        env['CB_TOKEN'] = str(values.get('token', ''))
        return env

    # ── preparing data ──────────────────────────────────────────────────────────

    def prepare(self, step_ids: Optional[List[str]] = None) -> None:
        """Generate every `[[data]]` entry (skipped when it is already there). A data
        entry with `steps = [...]` is only made when one of those steps runs."""
        for d in self.exp.data:
            if step_ids and d.get('steps') and not set(d['steps']) & set(step_ids):
                continue
            values = {**self.lab, 'seed': self.exp.seed}
            out = Path(expand(d['out'], values))
            if (out / '.complete').exists():
                self.echo(f'· data {d["name"]}: already at {out}')
                continue
            if self.dry_run:
                self.echo(f'· would generate {d["name"]} at {out}')
                continue
            args = {k: expand(v, values) if isinstance(v, str) else v
                    for k, v in (d.get('args') or {}).items()}
            if d.get('gen') not in ('dag', 'array', 'reuse', 'repos', 'lux', 'history'):
                raise SpecError(f"{self.exp.id} data {d['name']!r}: unknown gen {d.get('gen')!r}")
            formats = str(args.get('formats', ','.join(gen.FORMATS))).split(',')
            seed = int(args.get('seed', self.exp.seed))
            if d.get('gen') == 'history':
                tuning.gen_history(out, seed, int(args.get('pipelines', 30)),
                                   int(args.get('runs', 50)))
            elif d.get('gen') == 'lux':
                langs = str(args.get('langs', 'auto'))
                handoff.write_pipelines(out, int(args.get('rows', 10000)), seed,
                                        handoff.available_langs() if langs == 'auto'
                                        else langs.split(','))
                handoff.write_parts(out, int(args.get('tasks', 20)))
                handoff.write_contract(out)
            elif d.get('gen') == 'reuse':
                reuse.gen_pipelines(str(args['shape']).split(','), seed, out)
            elif d.get('gen') == 'repos':
                reuse.gen_repos(out, seed, str(args.get('shapes', ','.join(reuse.REPO_SHAPES)))
                                .split(','))
            elif d.get('gen') == 'array':
                gen.gen_arrays([int(x) for x in str(args['tasks']).split(',')], seed, out,
                               kinds=str(args.get('kinds', 'count')).split(','),
                               fail=str(args.get('fail', '1%')),
                               sleep=str(args.get('sleep', '1-30')),
                               parallel=int(args['parallel']) if args.get('parallel') else None,
                               formats=formats)
            else:
                gen.gen_dags(str(args['shape']).split(','), seed, out,
                             job=args.get('job', 'true'), formats=formats)
            (out / '.complete').write_text(now_iso() + '\n')
            self.echo(f'· data {d["name"]}: generated at {out}')

    # ── steps ───────────────────────────────────────────────────────────────────

    def run(self, step_ids: Optional[List[str]] = None, tools: Optional[List[str]] = None,
            reps: Optional[int] = None) -> int:
        steps = [self.exp.step(s) for s in step_ids] if step_ids else self.exp.steps
        lock = None if self.dry_run else take_lock()
        sampler = None
        if not self.dry_run and slurm.have('sdiag'):
            sampler = Sampler(self.out / SDIAG, float(self.lab.get('sdiag_every', 60)))
            sampler.start()
        try:
            for step in steps:
                self.run_step(step, tools, reps)
        except KeyboardInterrupt:
            self.echo('\n✖ interrupted: the run in progress had its jobs cancelled')
            raise
        finally:
            if sampler:
                sampler.stop.set()
            if self.proxy is not None:
                self.proxy.close()
                self.proxy = None
            if lock is not None:
                lock.close()
        if not self.dry_run:
            self.note_reps(steps, reps)
        return 1 if self.failures else 0

    def note_reps(self, steps: List[Step], reps: Optional[int]) -> None:
        path = self.out / MANIFEST
        manifest = read_manifest(self.out)
        manifest.setdefault('steps', {})
        for s in steps:
            manifest['steps'][s.id] = {'reps': reps or s.reps, 'warmup': s.warmup,
                                       'tools': s.tools, 'measure': s.measure}
        manifest['repetitions'] = max((v['reps'] for v in manifest['steps'].values()),
                                      default=None)
        path.write_text(json.dumps(manifest, indent=2) + '\n')

    def run_step(self, step: Step, only: Optional[List[str]], reps: Optional[int]) -> None:
        tools = [t for t in step.tools if not only or t in only]
        if step.tiers and self.tier not in step.tiers:
            self.echo(f'· {step.id}: not in the {self.tier} tier (runs in '
                      f'{", ".join(step.tiers)})')
            for t in tools:
                self.writer.skip(step.id, t, {}, f'runs in the {", ".join(step.tiers)} tier')
            return
        self.echo(f'▸ {self.exp.id} {step.id}: {step.title}')
        base = self.values(step, {})
        why = check_requires(step.requires, base)
        if why:
            self.echo(f'  skipped: {why}')
            for t in tools:
                self.writer.skip(step.id, t, {}, why)
            return
        if not self.dry_run:
            for cmd in step.before:
                subprocess.run(expand(cmd, base), shell=True, executable='/bin/bash')

        n = reps if reps is not None else step.reps
        for setting in settings(step, self.sets):
            values = self.values(step, setting)
            ready = []
            for t in tools:
                spec = self.tools.get(t) or {}
                if spec.get('planned'):
                    reason = f"not built yet: {spec['planned']}"
                else:
                    reason = check_requires(spec.get('requires') or [], values)
                if not reason and step.measure == 'fault':
                    reason = fault_reason(spec, str(values.get('fault', '')), values)
                if not reason and step.measure == 'api':
                    reason = api_reason(values)
                if not reason and step.measure == 'ha':
                    reason = api_reason({**values, 'store': 'postgres'})
                if not reason and step.measure in ('retry', 'snapshot', 'api', 'streams') \
                        and not spec.get(step.action):
                    reason = f'has no {step.action!r} command in tools.toml'
                if reason:
                    self.echo(f'  {t} {_fmt(setting)}: skipped, {reason}')
                    self.writer.skip(step.id, t, setting, reason)
                else:
                    ready.append(t)
            for rep in range(-step.warmup, n):
                for t in ready:
                    self.one(step, t, setting, values, rep)

        if not self.dry_run:
            for cmd in step.after:
                subprocess.run(expand(cmd, base), shell=True, executable='/bin/bash')

    def one(self, step: Step, tool: str, setting: Dict[str, Any], values: Dict[str, Any],
            rep: int) -> None:
        warm = rep < 0
        token = 'cb' + secrets.token_hex(4)
        values = {**values, 'rep': rep, 'token': token}
        src = values.get('dag')
        work = Path(str(values.get('work', '/tmp/catena-bench/work'))) / token
        values['work'] = str(work)
        if src:
            info = Path(str(src)) / 'dag.json'
            if info.exists():
                values['jobs'] = json.loads(info.read_text())['jobs']
            elif not self.dry_run:
                raise SpecError(f'{src} has no dag.json: run with --prepare, or '
                                '`catena-bench gen dag` first')
        if step.measure == 'fault':
            return self.one_fault(step, tool, setting, values, rep, warm, token, work, src)
        if step.measure == 'retry':
            return self.one_retry(step, tool, setting, values, rep, warm, token, work, src)
        if step.measure == 'snapshot':
            return self.one_snapshot(step, tool, setting, values, rep, warm, token)
        if step.measure == 'api':
            return self.one_api(step, tool, setting, values, rep, warm, token)
        if step.measure == 'streams':
            return self.one_streams(step, tool, setting, values, rep, warm, token, work)
        if step.measure == 'ha':
            return self.one_ha(step, tool, setting, values, rep, warm, token, work)
        if step.measure in ('roundtrip', 'seal', 'parts', 'contract'):
            return self.one_lux(step, tool, setting, values, rep, warm, token, work, src)
        if step.measure in ('recommend', 'replay', 'jump'):
            return self.one_tuning(step, tool, setting, values, rep, warm, token, work)
        cmd = self.command(tool, step, values)
        label = f"  {tool:<10} {_fmt(setting):<22} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f'{label}: {cmd}')
            return
        if src:
            gen.stamp(Path(str(src)), work, token)
        else:
            work.mkdir(parents=True, exist_ok=True)
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        if step.measure == 'complete':
            spec = self.tools[tool]
            probe = probes.prober(spec, values, self.dry_run) if values.get('probe_every') else None
            res = run_complete(cmd, step, values, log, self.env(values), probe)
            if spec.get('catena') and res.tasks:
                res.metrics.update(probes.compare_states(values['token'], res.tasks))
        else:
            run = run_watch if step.measure == 'watch' else run_once
            res = run(cmd, step, values, log, self.env(values))
        self.writer.sample(step.id, tool, setting, rep, warm, res.metrics, token)
        if not res.ok:
            self.failures += 0 if warm else 1
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'failed': res.note, 'token': token})
        elif res.note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': res.note, 'token': token})
        if step.measure == 'watch':
            rate = res.metrics.get('rpc_per_min')
            self.echo(f"{label}: {f'{rate:.1f} requests a minute' if rate is not None else '—'}"
                      f"{'  (' + res.note + ')' if res.note and res.ok else ''}"
                      f"{'' if res.ok else '  ✖ ' + res.note}")
        else:
            shown = res.metrics.get('accepted_s', res.metrics.get('wall_s'))
            self.echo(f"{label}: {f'{shown:.2f} s' if shown is not None else '—'}"
                      f"{'' if res.ok else '  ✖ ' + res.note}")
        if not self.keep and res.ok:
            shutil.rmtree(work, ignore_errors=True)


    def one_fault(self, step: Step, tool: str, setting: Dict[str, Any],
                  values: Dict[str, Any], rep: int, warm: bool, token: str, work: Path,
                  src: Any) -> None:
        """One repetition of a fault step (faults.py): start, break, recover, count."""
        fault = str(values['fault'])
        spec = self.tools[tool]
        label = f"  {tool:<10} {_fmt(setting):<22} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f"{label}: {expand(spec['start'], values, strict=False)}  "
                      f"[{fault}]")
            return
        gen.stamp(Path(str(src)), work, token)
        values = {**values, 'profile': values.get('cluster')}
        if fault in faults.PROXY_FAULTS:
            if self.proxy is None:
                self.proxy = faults.FaultProxy(*faults.upstream_of(str(values['cluster'])))
            values['profile'] = faults.faulty_profile(str(values['cluster']), self.proxy,
                                                      work / 'faulty.yml')
        # the same seed, repetition, tool and fault always break the same moment
        rng = random.Random(f'{self.exp.seed}:{fault}:{tool}:{rep}:{_fmt(setting)}')
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        m = faults.run_fault(fault, spec, values, lambda c, v: expand(c, v), log,
                             self.env(values), rng, self.proxy if fault in faults.PROXY_FAULTS else None,
                             step.timeout)
        note = m.pop('note', '')
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        if note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': note, 'token': token})
        self.echo(f"{label}: duplicates {m.get('duplicates', '—')}, missing "
                  f"{m.get('missing', '—')}, retry {'yes' if m.get('needed_retry') else 'no'}"
                  f"{', orphans ' + str(m['orphans']) if 'orphans' in m else ''}"
                  f"{'  (' + note + ')' if note else ''}")
        if not self.keep:
            shutil.rmtree(work, ignore_errors=True)


    def one_retry(self, step: Step, tool: str, setting: Dict[str, Any],
                  values: Dict[str, Any], rep: int, warm: bool, token: str, work: Path,
                  src: Any) -> None:
        """One repetition of a retry step (reuse.py): fail, retry, re-run, count."""
        spec = self.tools[tool]
        label = f"  {tool:<10} {_fmt(setting):<22} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            for phase in reuse.PHASES:
                if spec.get(phase):
                    self.echo(f"{label}: {phase}: {expand(spec[phase], values, strict=False)}")
            return
        if not slurm.wait_empty(timeout=120):
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'failed': 'the queue never emptied',
                               'token': token})
            self.failures += 0 if warm else 1
            return
        gen.stamp(Path(str(src)), work, token)
        # the same seed, repetition and setting choose the same jobs for every tool, and
        # each repetition chooses others ("a different failing job each time")
        rng = random.Random(f'{self.exp.seed}:{rep}:{_fmt(setting)}')
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        start = time.time()
        try:
            m = reuse.run_retry(spec, values, lambda c, v: expand(c, v), log,
                                self.env(values), rng, step.timeout)
        finally:
            # nothing of this repetition stays in the queue (a tool may leave jobs that
            # can never start, behind the failed one)
            left = [j['id'] for j in slurm.jobs_since(start)
                    if j['state'] in ('PENDING', 'RUNNING', 'REQUEUED', 'SUSPENDED')]
            slurm.cancel(left)
        note = m.pop('note', '')
        picks = {'fail': m.pop('failing_job'), 'only': m.pop('only_job')}
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                           'warmup': warm, 'token': token, 'jobs_chosen': picks,
                           **({'note': note} if note else {})})
        self.echo(f"{label}: unneeded {m['unneeded_reruns']}, missed {m['missed_reruns']}, "
                  f"changed {m['changed_outputs']}, wrong {m['wrong_outputs']}"
                  f"{', retry ' + format(m['retry_s'], '.1f') + ' s' if 'retry_s' in m else ''}"
                  f"{'  (' + note + ')' if note else ''}")
        if not self.keep and not note:
            shutil.rmtree(work, ignore_errors=True)

    def one_snapshot(self, step: Step, tool: str, setting: Dict[str, Any],
                     values: Dict[str, Any], rep: int, warm: bool, token: str) -> None:
        """One snapshot of one repository shape (reuse.py)."""
        spec = self.tools[tool]
        label = f"  {tool:<12} {_fmt(setting):<22} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f"{label}: {expand(spec['snapshot'], values, strict=False)}")
            return
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        m = reuse.snapshot_once(tool, spec, values, lambda c, v: expand(c, v), log,
                                self.env(values))
        note = m.pop('note', '')
        refusal = m.pop('refusal', None)
        digest = m.pop('hash', None)
        if digest:
            # the same tree must give the same hash every time
            key = (tool, _fmt(setting))
            first = self.hashes.setdefault(key, digest)
            m['hash_changes'] = int(digest != first)
            if not warm:
                reuse.write_hashes(self.out, str(values.get('repo', _fmt(setting))), digest)
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        extra = {k: v for k, v in (('note', note), ('refusal', refusal), ('hash', digest)) if v}
        if extra:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'token': token, **extra})
        shown = m.get('snapshot_s')
        self.echo(f"{label}: {f'{shown:.3f} s' if shown is not None else '—'}"
                  f"{'  ' + digest if digest else ''}"
                  f"{'  refused' if refusal else ''}{'  ✖ ' + note if note else ''}")
        if note and not warm:
            self.failures += 1


    def one_api(self, step: Step, tool: str, setting: Dict[str, Any],
                values: Dict[str, Any], rep: int, warm: bool, token: str) -> None:
        """One load run against catena serve on a seeded store (api.py)."""
        spec = self.tools[tool]
        kind, size = str(values['store']), str(values['size'])
        rate, seconds = float(values['rate']), float(values.get('seconds', 60))
        label = f"  {tool:<10} {_fmt(setting):<34} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f"{label}: {rate:g} req/s for {seconds:g} s on {kind} {size}")
            return
        url = api.store_url(kind, size, values)
        n = api.size_of(size)
        seeded = api.seed_store(url, n, int(values.get('events', 30)), self.exp.seed,
                                echo=lambda s: self.echo(f'    {s}'))
        if not seeded.get('skipped'):
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting,
                               'seeded': seeded, 'token': token})
        ids = api.sample_runs(url, seed=self.exp.seed)
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        with api.Server(expand(spec[step.action], values, strict=False), url, log,
                        self.env(values)) as server:
            m = api.load(server.url, server.token, rate, seconds, ids, seed=self.exp.seed + rep)
            m['server_rss_mb'] = server.rss_mb()
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        self.echo(f"{label}: list p95 {m.get('list_p95_ms', '—')} ms, detail p95 "
                  f"{m.get('detail_p95_ms', '—')} ms, {m['errors']} errors, "
                  f"{m['achieved_rps']} req/s")

    def one_streams(self, step: Step, tool: str, setting: Dict[str, Any],
                    values: Dict[str, Any], rep: int, warm: bool, token: str,
                    work: Path) -> None:
        """Live runs, N streams on them, ticks added to the runs; count what arrives."""
        spec = self.tools[tool]
        n = int(values['streams'])
        live = int(values.get('live_runs', 3))
        seconds = float(values.get('minutes', 1)) * 60
        label = f"  {tool:<10} {_fmt(setting):<22} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f"{label}: {n} streams over {live} live runs for {seconds:g} s")
            return
        work.mkdir(parents=True, exist_ok=True)
        store = str(work / 'streams.db')
        env = {**self.env(values), 'CATENA_STORE': store}
        # one job per run that sleeps past the end of the step, with a time limit to match
        limit = int(seconds // 60) + 5
        (work / 'live.yml').write_text(
            '---\n# catena-bench E6: a run that stays live while streams watch it\n'
            'version: 1.0\ncluster_profile: bench\njob_options:\n'
            f'  - live: &live {{cpus_per_task: 1, tasks: 1, memory_per_node: 64, '
            f'time_limit: {limit}}}\n'
            f'jobs:\n  - sleeper:\n      command: sleep {int(seconds) + 240}\n      job: *live\n')
        runs = [f'{token}-l{i}' for i in range(live)]
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        start = time.time()
        with open(log.with_suffix('.runs.log'), 'w') as out:
            for r in runs:
                subprocess.run(expand(spec['live'], {**values, 'run_id': r}), shell=True,
                               executable='/bin/bash', env=env, cwd=work, stdout=out,
                               stderr=subprocess.STDOUT, timeout=120)

        def finish() -> None:
            with open(log.with_suffix('.runs.log'), 'a') as out:
                for r in runs:
                    subprocess.run(expand(spec['cancel'], {**values, 'run_id': r}), shell=True,
                                   executable='/bin/bash', env=env, cwd=work, stdout=out,
                                   stderr=subprocess.STDOUT, timeout=120)
        try:
            with api.Server(expand(spec[step.action], values, strict=False), store, log,
                            env) as server:
                m = api.run_streams(server, store, runs, n, seconds,
                                    float(values.get('tick_every', 2)),
                                    float(values.get('interval', 2)), finish)
        finally:
            slurm.cancel([j['id'] for j in slurm.jobs_since(start)
                          if j['state'] in ('PENDING', 'RUNNING')])
        note = m.pop('note', '')
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        if note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': note, 'token': token})
        self.echo(f"{label}: {m['streams_open']} open, missed {m['missed_events']}, late "
                  f"{m['late_events']} of {m['ticks_sent']} ticks, list p95 during "
                  f"{m.get('list_during_streams_p95_ms', '—')} ms"
                  f"{'  (' + note + ')' if note else ''}")
        if not self.keep and not note:
            shutil.rmtree(work, ignore_errors=True)


    def one_ha(self, step: Step, tool: str, setting: Dict[str, Any], values: Dict[str, Any],
               rep: int, warm: bool, token: str, work: Path) -> None:
        """Replicas on one Postgres store, a webhook receiver, then one mode (ha.py)."""
        spec = self.tools[tool]
        mode = str(values.get('mode', 'chaos'))
        n = int(values.get('replicas', 3))
        label = f"  {tool:<10} {mode:<9} {_fmt(setting):<14} {'warm-up' if warm else f'rep {rep + 1}'}"
        if self.dry_run:
            self.echo(f"{label}: {n} replicas: {expand(spec[step.action], values, strict=False)}")
            return
        work.mkdir(parents=True, exist_ok=True)
        values = {**values, 'work': str(work)}
        store = api._pg_database(str(values['postgres']), 'catena_bench_e7')
        rng = random.Random(f'{self.exp.seed}:{step.id}:{rep}:{_fmt(setting)}')
        logs = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}'
        receiver = ha.Receiver()
        replicas = ha.Replicas(n, expand(spec[step.action], values, strict=False), store,
                               self.env(values), logs)
        start = time.time()
        try:
            for i in range(n):
                replicas.start(i)
            if mode == 'resume':
                out = ha.run_resume(replicas, values, token, rng, self.echo)
                m = {k: out[k] for k in ('missing_events', 'repeated_events', 'reconnects',
                                         'replica_stops', 'streams_ended') if k in out}
                note = out.get('note', '')
                shown = (f"missing {m.get('missing_events')}, repeated {m.get('repeated_events')}"
                         f" after {m.get('reconnects')} reconnects")
            else:
                out = ha.run_baseline_or_chaos(mode, replicas, receiver, values, token, rng,
                                               self.echo)
                runs = out['runs']
                m = {'wrong_webhooks': [int(r['webhooks'] != 1) for r in runs],
                     'hook_delay_s': [r['hook_delay_s'] for r in runs if 'hook_delay_s' in r],
                     'takeover_s': [t for t in out['takeovers'] if t is not None],
                     'takeovers_pending': out['takeovers_pending'],
                     'not_submitted': out['asked'] - out['submitted'],
                     'audit_missing': out['audit_missing']}
                bad = [f"{r['run_id']} sent {r['webhooks']}" for r in runs if r['webhooks'] != 1]
                note = ('webhooks: ' + ', '.join(bad[:5])) if bad else ''
                delays = m['hook_delay_s']
                shown = (f"{len(runs)} runs, {sum(m['wrong_webhooks'])} without exactly one "
                         f"webhook, takeovers {m['takeover_s'] or '—'}"
                         f"{', median webhook ' + format(sorted(delays)[len(delays) // 2], '.1f') + ' s after the end' if delays else ''}")
                self.writer.write({'step': step.id, 'tool': tool, 'setting': setting,
                                   'rep': rep, 'warmup': warm, 'token': token,
                                   'stops': out['stops'], 'runs': runs})
        finally:
            replicas.close()
            receiver.close()
            slurm.cancel([j['id'] for j in slurm.jobs_since(start)
                          if j['state'] in ('PENDING', 'RUNNING')])
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        if note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': note, 'token': token})
        self.echo(f"{label}: {shown}{'  (' + note + ')' if note else ''}")
        if not self.keep:
            shutil.rmtree(work, ignore_errors=True)


    def one_lux(self, step: Step, tool: str, setting: Dict[str, Any], values: Dict[str, Any],
                rep: int, warm: bool, token: str, work: Path, src: Any) -> None:
        """E3's steps (handoff.py): a round trip, a timed write, an array, the contract."""
        spec = self.tools[tool]
        label = f"  {tool:<10} {_fmt(setting):<26} {'warm-up' if warm else f'rep {rep + 1}'}"
        values = {**values, 'work': str(work)}
        if self.dry_run:
            self.echo(f"{label}: {expand(spec[step.action], values, strict=False)}")
            return
        if src:
            gen.stamp(Path(str(src)), work, token)
        work.mkdir(parents=True, exist_ok=True)
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        env = {**self.env(values), 'LUX_ROOT': str(work / 'lux')}
        start = time.time()
        try:
            if step.measure == 'roundtrip':
                m = handoff.run_roundtrip(spec, values, lambda c, v: expand(c, v), log, env,
                                          step.timeout)
                shown = (f"{m.get('unexpected_diffs')} unexpected and {m.get('known_diffs')} "
                         f"documented differences over {m.get('legs')} legs")
            elif step.measure == 'seal':
                m = handoff.seal_once(spec, values, lambda c, v: expand(c, v), log, env)
                shown = f"{m.get('write_s', '—')} s, {m.get('write_mb', '—')} MB"
            elif step.measure == 'parts':
                code = handoff.run_and_wait(expand(spec[step.action], values), work, env, log,
                                            step.timeout)
                m = {'exit_code': code,
                     **handoff.check_parts(work / 'lux', token, int(values.get('tasks', 20)))}
                shown = (f"{int(values.get('tasks', 20)) - m['parts_missing']} parts, "
                         f"{m['parts_doubled']} doubled, sealed {bool(m['sealed'])}")
            else:
                code = handoff.run_and_wait(expand(spec[step.action], values), work, env, log,
                                            step.timeout)
                m = {'exit_code': code,
                     **handoff.check_contract(work / 'lux', token, code, log.read_text())}
                shown = f"exit {code}"
        finally:
            slurm.cancel([j['id'] for j in slurm.jobs_since(start)
                          if j['state'] in ('PENDING', 'RUNNING')])
        note = m.pop('note', '')
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        if note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': note, 'token': token})
        self.echo(f"{label}: {shown}{'  (' + note + ')' if note else ''}")
        if not self.keep:
            shutil.rmtree(work, ignore_errors=True)


    def one_tuning(self, step: Step, tool: str, setting: Dict[str, Any], values: Dict[str, Any],
                   rep: int, warm: bool, token: str, work: Path) -> None:
        """E10's steps (tuning.py): rep n is pipeline n of the history. The command prints
        one JSON line of metrics."""
        spec = self.tools[tool]
        label = f"  {tool:<10} {_fmt(setting):<26} {'warm-up' if warm else f'rep {rep + 1}'}"
        values = {**values, 'work': str(work)}
        cmd = expand(spec[step.action], values, strict=False)
        if self.dry_run:
            self.echo(f"{label}: {cmd}")
            return
        log = self.out / 'logs' / step.id / f'{tool}-{_slug(setting)}-{rep + 1 if not warm else "w"}.log'
        m = tuning.run_json(expand(spec[step.action], values), log, self.env(values))
        pipeline = m.pop('pipeline', None)
        scored = m.pop('scored', None)
        if scored is not None and not warm:
            # kept with the results, so `check --answer-key` can score them against
            # another key (the booklet's hand-written one)
            folder = self.out / 'recommend'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'{pipeline}.json').write_text(json.dumps(scored, indent=1) + '\n')
        note = m.pop('note', '')
        self.writer.sample(step.id, tool, setting, rep, warm, m, token)
        if note:
            self.writer.write({'step': step.id, 'tool': tool, 'setting': setting, 'rep': rep,
                               'warmup': warm, 'note': note, 'token': token})
        if step.measure == 'recommend':
            shown = f"{pipeline}: {m.get('misses')} of {m.get('values')} values off the key"
        elif step.measure == 'jump':
            shown = (f"{pipeline}: {m.get('failures')} failures, {m.get('restored')} restored, "
                     f"{m.get('recovered_next')} next runs fine")
        else:
            shown = (f"{pipeline}: {m.get('failures')} failures, memory "
                     f"{m.get('mem_mbh', 0) / 1024:.0f} GB-h, {m.get('core_hours')} core-h")
        self.echo(f"{label}: {shown}{'  (' + note + ')' if note else ''}")
        if not self.keep:
            shutil.rmtree(work, ignore_errors=True)


def take_lock():
    """One run at a time per user: two runs would count each other's jobs (every count
    is "this user's jobs since the run began"). Held until the returned file closes."""
    import fcntl
    path = Path(os.environ.get('TMPDIR', '/tmp')) / f'catena-bench-{slurm.user()}.lock'
    f = open(path, 'a+')
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        raise SpecError(f'another catena-bench run of {slurm.user()} is going on '
                        f'(lock {path}): two at once would count each other\'s jobs')
    return f


def api_reason(values: Dict[str, Any]) -> Optional[str]:
    """Why an api step can't run a setting here, or None."""
    from importlib.util import find_spec
    if find_spec('fastapi') is None or find_spec('catena') is None:
        return "catena's server isn't installed (pip install 'catena[serve]')"
    if str(values.get('store')) == 'postgres':
        if not values.get('postgres'):
            return 'no Postgres: set CATENA_BENCH_POSTGRES=postgresql://... (or postgres in lab.toml)'
        if find_spec('catena_enterprise') is None or find_spec('psycopg') is None:
            return "Postgres needs catena-enterprise's store and psycopg installed"
    return None


def fault_reason(tool: dict, fault: str, values: Dict[str, Any]) -> Optional[str]:
    """Why a fault can't be applied to a tool, or None."""
    if fault not in faults.FAULTS:
        return f'unknown fault {fault!r}'
    if 'start' not in tool:
        return 'has no start command for fault steps'
    if fault in faults.PROXY_FAULTS and not tool.get('rest'):
        return "talks to slurmctld directly, not through slurmrestd, so this fault doesn't apply"
    if fault == 'ctld-restart' and not values.get('ctld_restart'):
        return 'the lab has no ctld_restart command (it needs root on the controller)'
    return None


def _fmt(setting: Dict[str, Any]) -> str:
    return ', '.join(f'{k}={v}' for k, v in setting.items()) or '-'


def _slug(setting: Dict[str, Any]) -> str:
    return gen.folder_name('_'.join(str(v) for v in setting.values())) or 'all'
