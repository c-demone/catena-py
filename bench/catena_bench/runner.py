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
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import random

from . import faults, gen, slurm
from .env import MANIFEST, read_manifest
from .spec import Experiment, SpecError, Step, by_tier, expand

SAMPLES = 'samples.jsonl'
SDIAG = 'sdiag.jsonl'

UNITS = {'wall_s': 's', 'cpu_s': 's', 'accepted_s': 's', 'per_job_ms': 'ms',
         'jobs_seen': 'jobs', 'duplicates': 'jobs', 'missing': 'jobs', 'rpc_total': 'rpcs',
         'rpc_user': 'rpcs', 'exit_code': '', 'submitted_twice': 'jobs', 'recovered': '',
         'needed_retry': '', 'orphans': 'jobs', 'recorded': '', 'answers_dropped': '',
         'rpc_per_min': 'rpcs/min'}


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
        if kind not in ('cmd', 'env', 'path'):
            raise SpecError(f'unknown requirement {req!r}: use cmd:, env: or path:')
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
            if value is None:
                continue
            self.write({'step': step, 'tool': tool, 'setting': setting, 'rep': rep,
                        'warmup': warmup, 'metric': metric, 'value': value,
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

    # ── values and commands ─────────────────────────────────────────────────────

    def values(self, step: Step, setting: Dict[str, Any]) -> Dict[str, Any]:
        v = {**self.lab, 'run': str(self.out), 'seed': self.exp.seed,
             'exp': self.exp.id.lower()}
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

    def prepare(self) -> None:
        """Generate every `[[data]]` entry (skipped when it is already there)."""
        for d in self.exp.data:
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
            if d.get('gen') != 'dag':
                raise SpecError(f"{self.exp.id} data {d['name']!r}: unknown gen {d.get('gen')!r}")
            gen.gen_dags(str(args['shape']).split(','), int(args.get('seed', self.exp.seed)),
                         out, job=args.get('job', 'true'),
                         formats=str(args.get('formats', ','.join(gen.FORMATS))).split(','))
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
