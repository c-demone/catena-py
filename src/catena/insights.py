# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Insights: what each job of a pipeline asked for and used over its recent runs, what
catena recommends for the next run, and (`optimize: auto`) applying it at submit.

Every run already keeps what its jobs asked for and, from Slurm accounting, what they
used (catena.runs.Run._capture). Insights read those records back, per job:

    catena insights mypipeline            # the table, with recommendations
    GET /api/v1/pipelines/{p}/insights    # the same, for catena-app and agents

What a job is, across runs
    The pipeline (runs.pipeline: the manifest's `name:`, else its path) and the job's
    name. A job's history then stops, going back in time, at the first run whose job
    ran different code (jobs.code, a hash of its script, command, arguments, container,
    modules and environment), or whose input was more than `size_factor` times bigger
    or smaller than the newest run's. Old measurements of a job that has changed say
    little about the next run.

What it recommends (OptimizeSpec holds the numbers; these are the defaults)
    memory      the 95th percentile of peak memory plus 20%, rounded up to 256 MB, and
                never below the highest peak seen; after an out-of-memory end, the
                request times 1.5
    time        the 95th percentile of elapsed time plus 30%, never below the longest;
                after a timeout, the limit times 2
    cpus        fewer when CPU efficiency (CPU time / (elapsed x CPUs)) stays under 50%:
                enough that the busiest run would have kept them 90% busy. Over 90% is
                flagged (more CPUs might help, if the code uses them), not changed
    partition   another partition this pipeline used whose recent queue wait was under
                half this one's (suggest only: catena doesn't know the job fits there)
    array       array_parallel sized so the array takes about an hour (suggest only;
                fairshare isn't read yet)
    reuse       a job that ran the same code on the same inputs as an earlier completed
                run, which `--from-run` could have reused (suggest only, until after 1.0)

Modes (`optimize:` in the manifest)
    off         no insights are applied (they can still be read)
    suggest     the default: recommendations are shown; one is applied only when someone
                applies it (`catena insights <p> --apply <job>`), and then at every
                submit until it is reset
    auto        memory, time and CPUs are applied at submit, within the cluster
                profile's `optimize_limits`, never below the highest peak (or longest
                run) seen. A job that then ends out of memory or by timeout pauses
                `auto` for that job: the next run asks for the manifest's own value
                again, until someone resumes it

The manifest stays the source of truth: applied values are recorded on the run
(jobs.requested, and a `tuned` event per job) and in the `tuning` table, never written
into the manifest.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models.job_manifest import OptimizeSpec

#: what `auto` may change: kind -> the manifest's sbatch option for it
AUTO_KINDS = ('memory', 'time', 'cpus')
FAILED_FOR = {'OUT_OF_MEMORY': 'memory', 'TIMEOUT': 'time'}
#: endings that a recommendation can learn from (a cancelled job says nothing)
LEARN_FROM = ('COMPLETED', 'OUT_OF_MEMORY', 'TIMEOUT', 'FAILED')


# ---------- identity ----------

def pipeline_key(name: Optional[str], manifest: Optional[str],
                 base_dir: Optional[str] = None, from_text: bool = False) -> Optional[str]:
    """What a pipeline's runs have in common: the manifest's `name:`, else its path. A
    manifest sent to `catena serve` as text sits in a new temporary folder every time,
    so its project folder (base_dir) stands for it instead."""
    if name:
        return str(name)
    if from_text and base_dir:
        return str(Path(base_dir) / 'manifest.yml')
    return str(manifest) if manifest else None


def display_name(pipeline: str) -> str:
    """A short name for a pipeline key: a name as it is, a path as folder/file."""
    if '/' not in pipeline and '\\' not in pipeline:
        return pipeline
    p = PurePosixPath(pipeline.replace('\\', '/'))
    return f'{p.parent.name}/{p.name}' if p.parent.name else p.name


def job_code(jobdef: Any, base_dir: Optional[Path] = None) -> str:
    """A hash of what a job runs: its script's bytes (when the file can be read), command,
    arguments, container, modules and environment. Lux variables are left out, since
    they name the run's own folders."""
    h = hashlib.sha256()
    script = getattr(jobdef, 'job_script', None)
    if script:
        path = Path(str(script))
        if not path.is_absolute() and base_dir is not None:
            path = Path(base_dir) / path
        try:
            h.update(path.read_bytes())
        except OSError:
            h.update(str(script).encode())
    env = {k: v for k, v in (getattr(jobdef, 'env_extra', None) or {}).items()
           if not k.startswith('LUX_')}
    parts = {
        'command': getattr(jobdef, 'command', None),
        'args': getattr(jobdef, 'job_script_args', None),
        'container': str(getattr(jobdef, 'container', None) or ''),
        'modules': getattr(jobdef, 'env_modules', None),
        'env': env,
        'array': str(getattr(jobdef, 'array', None) or ''),
    }
    h.update(json.dumps(parts, sort_keys=True, default=str).encode())
    return h.hexdigest()[:16]


# ---------- what a job asked for ----------

def requested_from(opts: Dict[str, Any]) -> Dict[str, Any]:
    """CPUs, memory (MB per node), time limit (minutes) and partition from a job's sbatch
    options as the manifest gives them. Memory per CPU is turned into per node."""
    from .lib.slurm_payload import memory_mb, time_minutes
    cpus = opts.get('cpus_per_task') or None
    out: Dict[str, Any] = {'cpus': int(cpus) if cpus else None, 'memory_mb': None,
                           'time_minutes': None, 'partition': opts.get('partition'),
                           'memory_field': 'memory_per_node'}
    try:
        if opts.get('memory_per_node') not in (None, ''):
            out['memory_mb'] = memory_mb(opts['memory_per_node'])
        elif opts.get('memory_per_cpu') not in (None, ''):
            out['memory_mb'] = memory_mb(opts['memory_per_cpu']) * (out['cpus'] or 1)
            out['memory_field'] = 'memory_per_cpu'
    except (TypeError, ValueError):
        pass
    try:
        if opts.get('time_limit') not in (None, ''):
            out['time_minutes'] = time_minutes(opts['time_limit'])
    except (TypeError, ValueError):
        pass
    return out


# ---------- one job in one run ----------

def _percentile(values: Sequence[float], p: float) -> Optional[float]:
    """Linear-interpolated percentile (as numpy's default); None for no values."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return float(vals[0])
    k = (len(vals) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return float(vals[lo] + (vals[hi] - vals[lo]) * (k - lo))


def _spread(values: Iterable[Optional[float]], p: float) -> Optional[Dict[str, float]]:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return {'p50': round(_percentile(vals, 50), 3), f'p{p:g}': round(_percentile(vals, p), 3),
            'max': round(max(vals), 3)}


def sample(run: Dict[str, Any], job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What one run of a job asked for and used, from its stored row; None for a job that
    didn't run (reused, skipped) or hasn't finished."""
    from .executors import FINAL_STATES
    state = job.get('state')
    if state not in FINAL_STATES or state in ('REUSED', 'SKIPPED'):
        return None
    d = job.get('details') or {}
    usage = d.get('usage') or {}
    req = dict(job.get('requested') or {})
    # what the scheduler says it gave, where catena didn't record what it asked for
    for key, field in (('cpus', 'cpus'), ('memory_mb', 'memory_mb'),
                       ('time_minutes', 'time_limit_minutes'), ('partition', 'partition')):
        if req.get(key) in (None, '') and d.get(field) not in (None, ''):
            req[key] = d[field]
    tasks = d.get('array_tasks') or job.get('tasks') or []
    task_elapsed = [t['end_time'] - t['start_time'] for t in tasks
                    if t.get('end_time') and t.get('start_time')]
    if task_elapsed:
        elapsed = max(task_elapsed)                     # the time limit is per task
        busy = sum(task_elapsed)
        starts = [t['start_time'] for t in tasks if t.get('start_time')]
        submit = d.get('submit_time')
        queued = (statistics.median(s - submit for s in starts) if submit and starts else None)
    else:
        elapsed = usage.get('elapsed_seconds')
        if elapsed is None and d.get('end_time') and d.get('start_time'):
            elapsed = d['end_time'] - d['start_time']
        busy = elapsed
        queued = (d['start_time'] - d['submit_time']
                  if d.get('start_time') and d.get('submit_time') else None)
    cpus = req.get('cpus') or None
    cpu_s = usage.get('cpu_seconds')
    efficiency = (cpu_s / (busy * cpus) if cpu_s is not None and busy and cpus else None)
    return {
        'run': run['run_id'], 'submitted': run.get('submitted'), 'ended': state,
        'requested': req, 'tuned': (job.get('requested') or {}).get('tuned') or {},
        'elapsed_s': elapsed, 'busy_s': busy, 'cpu_s': cpu_s,
        'peak_mb': usage.get('peak_memory_mb'), 'queued_s': queued,
        'efficiency': efficiency, 'tasks': len(tasks) or None,
        'core_hours': (cpus * busy / 3600 if cpus and busy else None),
        'code': job.get('code'), 'input_bytes': input_bytes(run, job),
        'array': job.get('array'),
    }


def input_bytes(run: Dict[str, Any], job: Dict[str, Any]) -> Optional[int]:
    """The size of a job's Lux inputs in that run, from the producers' manifests, when
    this machine can read them (a remote run's Lux root is on the cluster: None)."""
    inputs = job.get('inputs') or {}
    root = run.get('lux_root')
    if not inputs or not root or run.get('remote'):
        return None
    from .lib.lux import parse_ref, run_folder
    total, seen = 0, False
    for ref in inputs.values():
        try:
            producer, output = parse_ref(ref)
        except ValueError:
            continue
        # a reused producer's output sits in the run it came from
        source = run['run_id']
        for j in run.get('jobs') or []:
            if j.get('name') == producer and j.get('reused_from'):
                source = j['reused_from']
        manifest = Path(str(run_folder(root, source))) / producer / output / '_lux.json'
        try:
            files = json.loads(manifest.read_text()).get('files') or []
        except (OSError, ValueError):
            continue
        total += sum(int(f.get('bytes') or 0) for f in files)
        seen = True
    return total if seen else None


def history(samples: List[Dict[str, Any]], spec: OptimizeSpec,
            code: Optional[str] = None) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """A job's samples (newest first) that still describe it: back to the first run that
    ran other code than `code` (default: the newest run's) or had an input more than
    `size_factor` times bigger or smaller than the newest. Returns (kept, left_out)."""
    kept: List[Dict[str, Any]] = []
    left = {'code_changed': 0, 'input_size_changed': 0}
    if not samples:
        return kept, left
    code = code or samples[0].get('code')
    size = samples[0].get('input_bytes')
    for i, s in enumerate(samples):
        if code and s.get('code') and s['code'] != code:
            left['code_changed'] = len(samples) - i
            break
        if size and s.get('input_bytes'):
            ratio = max(size, s['input_bytes']) / max(1, min(size, s['input_bytes']))
            if ratio > spec.size_factor:
                left['input_size_changed'] = len(samples) - i
                break
        kept.append(s)
    return kept, left


# ---------- recommendations ----------

def _rec(kind: str, field: str, current: Any, value: Any, unit: str, reason: str,
         runs: int, auto: bool, floor: Any = None) -> Dict[str, Any]:
    return {'kind': kind, 'field': field, 'current': current, 'value': value, 'unit': unit,
            'reason': reason, 'runs': runs, 'auto': auto, 'floor': floor}


def _changed(current: Optional[float], value: Optional[float], spec: OptimizeSpec) -> bool:
    """A recommendation worth making: no current value, or a change of min_change or more."""
    if value is None:
        return False
    if not current:
        return True
    return abs(value - current) / current >= spec.min_change


def manifest_request(latest: Dict[str, Any]) -> Dict[str, Any]:
    """What the job's manifest asks for, from its newest run: the run's request with any
    value `optimize` changed put back as it was."""
    req = dict(latest['requested'])
    for kind, change in (latest.get('tuned') or {}).items():
        key = {'memory': 'memory_mb', 'time': 'time_minutes', 'cpus': 'cpus'}.get(kind)
        if key:
            req[key] = change.get('from')
    return req


def recommend(samples: List[Dict[str, Any]], spec: OptimizeSpec,
              pipeline_waits: Optional[Dict[str, List[float]]] = None,
              current: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Recommendations for a job from its history (newest first), against `current`
    (what it would ask for otherwise; default the manifest's values in the newest run).

    The out-of-memory and timeout rules start from what the failed run asked for."""
    if not samples:
        return []
    out: List[Dict[str, Any]] = []
    latest = samples[0]
    req = current or manifest_request(latest)
    asked = latest['requested']
    done = [s for s in samples if s['ended'] == 'COMPLETED']
    p = spec.percentile
    mem_field = req.get('memory_field') or 'memory_per_node'

    # memory: a run that ran out of memory used at least what it asked for, so its
    # request counts as its peak (leaving those runs out makes a job that sometimes runs
    # out of memory look smaller than it is: test plan E10)
    peaks = [s['peak_mb'] for s in done if s.get('peak_mb')]
    peaks += [max(s.get('peak_mb') or 0, s['requested'].get('memory_mb') or 0)
              for s in samples if s['ended'] == 'OUT_OF_MEMORY'
              and s['requested'].get('memory_mb')]
    seen_peak = max([s['peak_mb'] for s in samples if s.get('peak_mb')] or [0]) or None
    cur = req.get('memory_mb')
    based = None                              # from the peaks, once there are enough
    if len(peaks) >= spec.min_runs:
        target = _percentile(peaks, p) * (1 + spec.memory_headroom)
        based = _round_up(max(target, max(peaks)), spec.memory_step_mb)
    if latest['ended'] == 'OUT_OF_MEMORY' and asked.get('memory_mb'):
        failed = asked['memory_mb']
        value = max(_round_up(failed * spec.oom_factor, spec.memory_step_mb), based or 0)
        out.append(_rec('memory', mem_field, cur, value, 'MB',
                        f"the last run ({latest['run']}) ran out of memory with {failed:.0f} MB",
                        len(samples), True, floor=seen_peak))
    elif based is not None and _changed(cur, based, spec):
        out.append(_rec('memory', mem_field, cur, based, 'MB',
                        f"peak memory over {len(peaks)} runs: p{p:g} "
                        f"{_percentile(peaks, p):.0f} MB, highest {max(peaks):.0f} MB; "
                        f"plus {spec.memory_headroom:.0%}", len(peaks), True,
                        floor=seen_peak))

    # time limit: likewise, a run that timed out ran at least its limit
    elapsed = [s['elapsed_s'] for s in done if s.get('elapsed_s')]
    elapsed += [max(s.get('elapsed_s') or 0, (s['requested'].get('time_minutes') or 0) * 60)
                for s in samples if s['ended'] == 'TIMEOUT'
                and s['requested'].get('time_minutes')]
    seen_long = max([s['elapsed_s'] for s in samples if s.get('elapsed_s')] or [0]) or None
    cur = req.get('time_minutes')
    if latest['ended'] == 'TIMEOUT' and asked.get('time_minutes'):
        failed = asked['time_minutes']
        value = int(math.ceil(failed * spec.timeout_factor))
        out.append(_rec('time', 'time_limit', cur, value, 'min',
                        f"the last run ({latest['run']}) reached its {failed} minute limit",
                        len(samples), True,
                        floor=math.ceil(seen_long / 60) if seen_long else None))
    elif len(elapsed) >= spec.min_runs:
        target = _percentile(elapsed, p) * (1 + spec.time_headroom) / 60
        value = max(1, int(math.ceil(max(target, max(elapsed) / 60))))
        if _changed(cur, value, spec):
            out.append(_rec('time', 'time_limit', cur, value, 'min',
                            f"elapsed over {len(elapsed)} runs: p{p:g} "
                            f"{_minutes(_percentile(elapsed, p))}, longest "
                            f"{_minutes(max(elapsed))}; plus {spec.time_headroom:.0%}",
                            len(elapsed), True,
                            floor=math.ceil(seen_long / 60) if seen_long else None))

    # CPUs: how many the job kept busy, against what the manifest asks for (a run that
    # `auto` already gave fewer CPUs looks busier than the job is with the manifest's)
    cpus = req.get('cpus')
    used = [s['cpu_s'] / s['busy_s'] for s in done
            if s.get('cpu_s') is not None and s.get('busy_s')]
    eff = [s['efficiency'] for s in done if s.get('efficiency') is not None]
    if cpus and len(used) >= spec.min_runs:
        med = statistics.median(used) / cpus
        if med < spec.cpu_low and cpus > 1:
            value = max(1, int(math.ceil(_percentile(used, p) / spec.cpu_high)))
            if value < cpus:
                out.append(_rec('cpus', 'cpus_per_task', cpus, value, 'CPUs',
                                f"CPU efficiency {med:.0%} with {cpus} CPUs (median of "
                                f"{len(used)} runs): the busiest used "
                                f"{_percentile(used, p):.1f}", len(used), True))
        elif len(eff) >= spec.min_runs and statistics.median(eff) > spec.cpu_high:
            out.append(_rec('cpus', 'cpus_per_task', cpus, None, 'CPUs',
                            f"CPU efficiency {statistics.median(eff):.0%}: the CPUs stay "
                            f"busy, so more might make it faster, if the code uses them",
                            len(eff), False))

    # partition: another one this pipeline uses with a much shorter wait
    part = req.get('partition')
    waits = pipeline_waits or {}
    if part and part in waits and len(waits[part]) >= spec.min_runs:
        mine = statistics.median(waits[part])
        best = min(((statistics.median(w), name) for name, w in waits.items()
                    if name != part and len(w) >= spec.min_runs), default=None)
        if best and mine >= 60 and best[0] < mine / 2:
            out.append(_rec('partition', 'partition', part, best[1], '',
                            f"jobs of this pipeline waited {_minutes(mine)} (median) on "
                            f"{part} and {_minutes(best[0])} on {best[1]}; check that the "
                            f"job fits there", len(waits[part]), False))

    # array parallelism
    arr = latest.get('array') or {}
    if arr.get('count') and latest.get('tasks') and done:
        rec = _array_parallel(arr, done, spec)
        if rec:
            out.append(rec)
    return out


def _array_parallel(arr: Dict[str, Any], done: List[Dict[str, Any]],
                    spec: OptimizeSpec) -> Optional[Dict[str, Any]]:
    """array_parallel that would run the array in about array_target_minutes."""
    count = int(arr['count'])
    slurm = str(arr.get('slurm') or '')
    current = int(slurm.rsplit('%', 1)[1]) if '%' in slurm else None
    per_task = [s['busy_s'] / s['tasks'] for s in done if s.get('busy_s') and s.get('tasks')]
    if not per_task or count < 2:
        return None
    t = statistics.median(per_task)
    need = max(1, min(count, int(math.ceil(count * t / (spec.array_target_minutes * 60)))))
    if current is None:
        if need >= count / 2:
            return None                          # no cap, and one wouldn't save much
        reason = (f"{count} tasks of about {_minutes(t)} each finish in about "
                  f"{spec.array_target_minutes:g} minutes with {need} at a time; a cap "
                  f"leaves room for other users")
    else:
        if not (need > current * 1.5 or need < current / 2):
            return None
        reason = (f"with {current} at a time, {count} tasks of about {_minutes(t)} take "
                  f"about {_minutes(math.ceil(count / current) * t)}; {need} at a time "
                  f"takes about {spec.array_target_minutes:g} minutes")
    return _rec('array', 'array_parallel', current, need, 'tasks', reason, len(per_task), False)


def reuse_hints(runs: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """job -> a suggestion to reuse it: in the newest run it ran the same code as in an
    earlier completed run, and so did every job it reads from (and theirs), so it
    produced what it had produced before. Suggest only, until after 1.0."""
    if len(runs) < 2:
        return {}
    newest = {j['name']: j for j in runs[0].get('jobs') or []}
    out: Dict[str, Dict[str, Any]] = {}

    def same_as(job: str, run: Dict[str, Any], seen: frozenset) -> bool:
        a = newest.get(job)
        b = next((j for j in run.get('jobs') or [] if j['name'] == job), None)
        if a is None or b is None or job in seen:
            return False
        if not a.get('code') or a.get('code') != b.get('code'):
            return False
        if b.get('state') not in ('COMPLETED', 'REUSED'):
            return False
        from .lib.lux import parse_ref
        for ref in (a.get('inputs') or {}).values():
            try:
                producer, _ = parse_ref(ref)
            except ValueError:
                return False
            if not same_as(producer, run, seen | {job}):
                return False
        return True

    for name, j in newest.items():
        if j.get('state') != 'COMPLETED':
            continue                             # reused already, or didn't finish
        for run in runs[1:]:
            if same_as(name, run, frozenset()):
                out[name] = _rec('reuse', 'from_run', None, run['run_id'], '',
                                 f"it ran the same code on the same Lux inputs as in "
                                 f"{run['run_id']}; if it reads nothing else that "
                                 f"changes, `catena run <manifest> --from-run "
                                 f"{run['run_id']} --only <the jobs that changed>` reuses "
                                 f"its outputs", 2, False)
                break
    return out


def _round_up(value: float, step: int) -> int:
    return int(math.ceil(value / step) * step)


def _minutes(seconds: Optional[float]) -> str:
    if seconds is None:
        return '-'
    if seconds < 90:
        return f'{seconds:.0f} s'
    if seconds < 5400:
        return f'{seconds / 60:.0f} min'
    return f'{seconds / 3600:.1f} h'


# ---------- a pipeline ----------

def spec_of(run: Optional[Dict[str, Any]]) -> OptimizeSpec:
    """The newest run's `optimize:` settings (the manifest's when it was submitted)."""
    data = (run or {}).get('optimize') or {}
    try:
        return OptimizeSpec(**data)
    except Exception:
        return OptimizeSpec()


def resolve(store, name: str, owner: Optional[str] = None) -> str:
    """A pipeline's key from what someone typed: the key itself, its short name
    (display_name), or the path of a manifest file. LookupError if none or several."""
    rows = store.pipelines(owner=owner, limit=10_000)
    keys = [r['pipeline'] for r in rows]
    if name in keys:
        return name
    path = Path(name).expanduser()
    if path.is_file():
        try:
            from .lib.yaml_loader import Loader, safe_loader
            with open(path) as f:
                data = safe_loader(f, Loader=Loader) or {}
            key = pipeline_key(data.get('name'), str(path.resolve()))
        except Exception:
            key = str(path.resolve())
        if key in keys:
            return key
    matches = [k for k in keys if display_name(k) == name
               or PurePosixPath(k.replace('\\', '/')).stem == name]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise LookupError(f"no runs of a pipeline called '{name}'")
    raise LookupError(f"'{name}' could be any of: {', '.join(matches)}")


def pipeline_insights(store, pipeline: str, owner: Optional[str] = None,
                      window: Optional[int] = None, job: Optional[str] = None) -> Dict[str, Any]:
    """Everything `catena insights` shows for one pipeline."""
    newest = store.pipeline_runs(pipeline, limit=1, owner=owner)
    spec = spec_of(newest[0] if newest else None)
    window = window or spec.window
    runs = store.pipeline_runs(pipeline, limit=window, owner=owner)
    tuning = store.tuning(pipeline, owner=_tuning_owner(owner, runs))
    waits = _waits(runs)
    hints = reuse_hints(runs)
    names: List[str] = []
    for run in runs:
        for j in run.get('jobs') or []:
            if j['name'] not in names:
                names.append(j['name'])
    jobs = []
    for name in names:
        if job and name != job:
            continue
        samples = [s for s in (sample(run, j) for run in runs for j in run.get('jobs') or []
                               if j['name'] == name) if s]
        kept, left = history(samples, spec)
        recs = recommend(kept, spec, waits)
        if name in hints:
            recs.append(hints[name])
        jobs.append(_job_report(name, kept, left, recs, tuning.get(name), spec))
    return {
        'pipeline': pipeline, 'name': display_name(pipeline),
        'manifest': newest[0].get('manifest') if newest else None,
        'mode': spec.mode, 'settings': spec.model_dump(), 'window': window,
        'runs': len(runs), 'jobs': jobs,
    }


def _job_report(name: str, kept: List[Dict[str, Any]], left: Dict[str, int],
                recs: List[Dict[str, Any]], tuning: Optional[Dict[str, Any]],
                spec: OptimizeSpec) -> Dict[str, Any]:
    p = spec.percentile
    endings: Dict[str, int] = {}
    for s in kept:
        endings[s['ended']] = endings.get(s['ended'], 0) + 1
    latest = kept[0] if kept else None
    core = [s['core_hours'] for s in kept if s.get('core_hours') is not None]
    return {
        'job': name, 'runs': len(kept), 'left_out': left,
        'latest_run': latest['run'] if latest else None,
        'requested': {k: v for k, v in (latest['requested'] if latest else {}).items()
                      if k != 'tuned'},
        'tuned_in_latest': latest['tuned'] if latest else {},
        'used': {
            'peak_memory_mb': _spread((s.get('peak_mb') for s in kept), p),
            'elapsed_seconds': _spread((s.get('elapsed_s') for s in kept), p),
            'cpu_efficiency': _spread((s.get('efficiency') for s in kept), p),
        },
        'queue_wait_seconds': _spread((s.get('queued_s') for s in kept), p),
        'core_hours': {'total': round(sum(core), 3), 'per_run': round(sum(core) / len(core), 3)}
        if core else None,
        'endings': endings,
        'recommendations': recs,
        'tuning': ({'overrides': tuning['overrides'], 'paused': tuning['paused'],
                    'reason': tuning.get('reason'), 'updated': tuning.get('updated'),
                    'updated_by': tuning.get('updated_by')} if tuning else None),
    }


def _waits(runs: List[Dict[str, Any]]) -> Dict[str, List[float]]:
    """partition -> queue waits of this pipeline's jobs in these runs."""
    out: Dict[str, List[float]] = {}
    for run in runs:
        for j in run.get('jobs') or []:
            s = sample(run, j)
            if s and s.get('queued_s') is not None and s['requested'].get('partition'):
                out.setdefault(s['requested']['partition'], []).append(s['queued_s'])
    return out


def _tuning_owner(owner: Optional[str], runs: List[Dict[str, Any]]) -> Optional[str]:
    """Tuning rows belong to whoever submits the runs: the caller, or (an admin looking)
    the newest run's owner."""
    if owner is not None:
        return owner
    return runs[0].get('owner') if runs else None


# ---------- applying at submit ----------

class Tuner:
    """Applies tuning to a manifest's jobs at submit (catena.jobs.factory.Manifest)."""

    def __init__(self, store, pipeline: str, spec: Optional[OptimizeSpec],
                 owner: Optional[str] = None, limits: Optional[Dict[str, Any]] = None):
        self.store = store
        self.pipeline = pipeline
        self.spec = spec or OptimizeSpec()
        self.owner = owner
        self.limits = limits or {}
        self.notes: Dict[str, List[str]] = {}
        if self.spec.mode == 'off':
            self.runs, self.tuning = [], {}
            return
        self.runs = store.pipeline_runs(pipeline, limit=self.spec.window, owner=owner)
        self.tuning = store.tuning(pipeline, owner=owner)

    def apply(self, job: str, opts: Dict[str, Any],
              code: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """(the job's sbatch options with tuning applied, what it asks for) where the
        second also says, under 'tuned', what changed: {kind: {from, to, reason, by}}."""
        requested = requested_from(opts)
        if self.spec.mode == 'off':
            return opts, requested
        row = self.tuning.get(job) or {}
        if row.get('paused'):
            requested['paused'] = row.get('reason') or True
            return opts, requested
        wanted: Dict[str, Tuple[Any, str, str, Optional[float]]] = {}
        samples = [s for s in (sample(run, j) for run in self.runs
                               for j in run.get('jobs') or [] if j['name'] == job) if s]
        kept, _ = history(samples, self.spec, code=code)
        recs = recommend(kept, self.spec, current=requested)
        if self.spec.mode == 'auto':
            for rec in recs:
                if rec['kind'] in AUTO_KINDS and rec['auto'] and rec['value'] is not None:
                    wanted[rec['kind']] = (rec['value'], rec['reason'], 'auto', rec.get('floor'))
        # values someone applied by hand win over auto's
        for kind, value in (row.get('overrides') or {}).items():
            if kind in AUTO_KINDS and value is not None:
                floor = next((r.get('floor') for r in recs if r['kind'] == kind), None)
                wanted[kind] = (value, f"applied by {row.get('updated_by') or 'a user'}",
                                'user', floor)
        tuned: Dict[str, Dict[str, Any]] = {}
        opts = dict(opts)
        for kind, (value, reason, by, floor) in wanted.items():
            value = self._within_limits(job, kind, value, floor)
            if value is None:
                continue
            current = requested[{'memory': 'memory_mb', 'time': 'time_minutes',
                                 'cpus': 'cpus'}[kind]]
            if current == value:
                continue
            _set(opts, kind, value, requested)
            tuned[kind] = {'from': current, 'to': value, 'reason': reason, 'by': by}
        if tuned:
            requested = requested_from(opts)
            requested['tuned'] = tuned
        return opts, requested

    def _within_limits(self, job: str, kind: str, value: float,
                       floor: Optional[float]) -> Optional[float]:
        """The value clamped to the cluster's optimize_limits; None (and a note) when
        that would go below the floor (the highest peak, or the longest run, seen)."""
        key = {'memory': 'memory_mb', 'time': 'time_minutes', 'cpus': 'cpus'}[kind]
        bounds = self.limits.get(key) or {}
        out = value
        if 'max' in bounds:
            out = min(out, bounds['max'])
        if 'min' in bounds:
            out = max(out, bounds['min'])
        if floor is not None and kind != 'cpus':
            needed = (_round_up(floor, self.spec.memory_step_mb) if kind == 'memory'
                      else int(math.ceil(floor)))
            if out < needed:
                self.notes.setdefault(job, []).append(
                    f"{kind}: the cluster's limit ({bounds}) is below what the job has "
                    f"needed ({needed}); left as the manifest has it")
                return None
        return int(out)


def _set(opts: Dict[str, Any], kind: str, value: int, requested: Dict[str, Any]) -> None:
    """Write a tuned value into sbatch options, in the field the manifest uses."""
    if kind == 'memory':
        if requested.get('memory_field') == 'memory_per_cpu':
            opts['memory_per_cpu'] = int(math.ceil(value / (requested.get('cpus') or 1)))
        else:
            opts.pop('memory_per_cpu', None)
            opts['memory_per_node'] = int(value)
    elif kind == 'time':
        opts['time_limit'] = int(value)
    elif kind == 'cpus':
        opts['cpus_per_task'] = int(value)


def record_tuned(store, run_id: str, jobs: Iterable[Dict[str, Any]], mode: str) -> int:
    """A `tuned` event per job whose requests were changed at submit."""
    n = 0
    for job in jobs:
        tuned = (job.get('requested') or {}).get('tuned')
        if tuned:
            store.add_event(run_id, job['name'], 'tuned',
                            {'action': 'applied', 'mode': mode, 'changes': tuned})
            n += 1
    return n


# ---------- after a job ends ----------

def after_final(run, job, state: str) -> bool:
    """A job that ran out of memory or time after `optimize` changed that request: pause
    tuning for the job (the next run asks for the manifest's value again) and record a
    `tuned` event saying so. True when it paused."""
    kind = FAILED_FOR.get(state)
    tuned = (job.row.get('requested') or {}).get('tuned') or {}
    if kind is None or kind not in tuned:
        return False
    if any(e['kind'] == 'tuned' and (e.get('data') or {}).get('action') == 'restored'
           for e in run.store.events(run.run_id, job.name)):
        return False                             # already done on an earlier look
    pipeline = run.record.get('pipeline') or run.record.get('manifest')
    owner = run.record.get('owner')
    change = tuned[kind]
    reason = (f"{state} in run {run.run_id} after {kind} went from {change['from']} to "
              f"{change['to']}")
    row = run.store.tuning(pipeline, owner=owner).get(job.name) or {}
    overrides = {k: v for k, v in (row.get('overrides') or {}).items() if k != kind}
    run.store.put_tuning(pipeline, job.name, owner=owner, overrides=overrides, paused=True,
                         reason=reason, by='catena')
    run.store.add_event(run.run_id, job.name, 'tuned',
                        {'action': 'restored', 'paused': True, 'reason': reason,
                         'changes': {kind: {'from': change['to'], 'to': change['from']}},
                         'next': f"catena retry {run.run_id} asks for {change['from']} again; "
                                 f"`catena insights {display_name(pipeline)} --resume "
                                 f"{job.name}` turns tuning back on"})
    return True


# ---------- changing tuning by hand ----------

def apply_recommendations(store, pipeline: str, job: str, owner: Optional[str],
                          kinds: Optional[Sequence[str]] = None,
                          by: Optional[str] = None) -> Dict[str, Any]:
    """Keep the job's current memory, time or CPU recommendations (all, or `kinds`) as
    values applied at every submit until reset. Returns the new overrides."""
    report = pipeline_insights(store, pipeline, owner=owner, job=job)
    if not report['jobs']:
        raise LookupError(f"pipeline {display_name(pipeline)} has no job {job}")
    recs = [r for r in report['jobs'][0]['recommendations']
            if r['kind'] in AUTO_KINDS and r['value'] is not None
            and (not kinds or r['kind'] in kinds)]
    if not recs:
        raise LookupError(f"no memory, time or CPU recommendation for {job} to apply")
    tuning_owner = _tuning_owner(owner, store.pipeline_runs(pipeline, limit=1, owner=owner))
    row = store.tuning(pipeline, owner=tuning_owner).get(job) or {}
    overrides = {**(row.get('overrides') or {}), **{r['kind']: r['value'] for r in recs}}
    store.put_tuning(pipeline, job, owner=tuning_owner, overrides=overrides, by=by,
                     reason=f"applied {', '.join(r['kind'] for r in recs)}")
    return overrides


def reset(store, pipeline: str, job: str, owner: Optional[str]) -> bool:
    """Forget a job's applied values and pause: the manifest's own values again."""
    tuning_owner = _tuning_owner(owner, store.pipeline_runs(pipeline, limit=1, owner=owner))
    return store.delete_tuning(pipeline, job, owner=tuning_owner)


def resume(store, pipeline: str, job: str, owner: Optional[str],
           by: Optional[str] = None) -> None:
    """Turn tuning back on for a job that a failure paused."""
    tuning_owner = _tuning_owner(owner, store.pipeline_runs(pipeline, limit=1, owner=owner))
    store.put_tuning(pipeline, job, owner=tuning_owner, paused=False, reason='resumed', by=by)
