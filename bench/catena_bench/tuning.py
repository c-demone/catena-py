# SPDX-License-Identifier: AGPL-3.0-only
"""
E10: recommendations that are right, tuning that is safe (booklet section 10,
procedure e10.typ, C-159). Tests catena's Insights (catena.insights) and
`optimize: auto`.

    catena-bench gen history --seed 10 --pipelines 30 --runs 50 --out /lab/e10
    catena-bench seff-report /lab/e10 --pipelines 10 > seff.txt
    catena-bench load-history /lab/e10 --store /lab/e10/e10.db
    catena-bench run E10 --prepare

The history generator
    Each pipeline has 2 to 4 jobs, and each job a true distribution of peak memory,
    elapsed time and CPUs kept busy (log-normal, a few percent wide), and what its
    manifest asks for. About 40% of jobs over-ask (2.5 to 6 times the memory they use,
    3 to 8 times the time, CPUs mostly idle), 15% under-ask memory (so some runs end
    out of memory), and the rest ask for about the right amount. history.jsonl holds
    `runs` runs of each pipeline as Slurm accounting would report them; truth.json the
    distributions; answer-key.csv what a careful person would set from the same history
    (below). The booklet's hand-written key, from seff-report, can replace it.

The generator's answer key
    memory  the true 95th percentile of peak memory plus 20%, rounded up to 256 MB
    time    the true 95th percentile of elapsed time plus 30%, in whole minutes
    cpus    when the job keeps under half of its CPUs busy, enough CPUs that the true
            95th percentile of CPUs in use would keep them 90% busy; otherwise as asked

Scoring
    A value is a miss when it is more than 10% (and more than one step: 256 MB, one
    minute, one CPU) from the key. Insights recommends no change under 10%, so where it
    kept the manifest's value, that value is a miss only when it is more than 20% from
    the key.

Steps (each rep is one pipeline: rep n is pipeline n of the history)
    recommend   load the pipeline's history into a fresh run store and ask catena's
                Insights; score each memory, time and CPU value (recommended, or kept)
                against the key. misses: values more than 10% from the key
    replay      run the pipeline `runs` times in one mode (off, suggest or auto) against
                a fresh run store holding its first `warm` runs: catena's Tuner sets
                each job's requests as at submit, the job's use is drawn from its true
                distribution (inputs growing as truth.json says), and a run whose peak
                is over its memory, or elapsed over its limit, ends out of memory or by
                timeout, which catena's after_final hook sees as it would from Slurm.
                This exercises catena's own code end to end without a cluster: the
                cluster only adds hours and noise (CA$0, as the booklet says)
    jump        auto mode, one job whose input doubles without warning after 20 runs:
                either no failure (the margin held), or one failure followed by tuning
                paused for the job and the next run asking for the manifest's value
"""
from __future__ import annotations

import csv
import json
import math
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

Z95 = 1.6449                               # the standard normal's 95th percentile


# ── the history generator ───────────────────────────────────────────────────────

def _job_truth(rng: random.Random, name: str) -> Dict[str, Any]:
    """One job's true use, what its manifest asks for and whether its input grows."""
    kind = rng.choices(['over', 'under', 'right'], [0.40, 0.15, 0.45])[0]
    peak = math.exp(rng.uniform(math.log(400), math.log(32000)))      # median MB
    elapsed = math.exp(rng.uniform(math.log(120), math.log(7200)))    # median seconds
    cpus = rng.choice([1, 2, 4, 8, 16])
    sigma_m, sigma_t = rng.uniform(0.02, 0.06), rng.uniform(0.03, 0.08)
    if kind == 'over':
        ask_mem, ask_time = peak * rng.uniform(2.5, 6), elapsed * rng.uniform(3, 8) / 60
        busy = rng.uniform(0.1, 0.35)
    elif kind == 'under':
        ask_mem, ask_time = peak * rng.uniform(1.0, 1.06), elapsed * rng.uniform(1.6, 2.2) / 60
        busy = rng.uniform(0.6, 0.85)
    else:
        ask_mem, ask_time = peak * rng.uniform(1.3, 1.5), elapsed * rng.uniform(1.4, 1.7) / 60
        busy = rng.choice([rng.uniform(0.6, 0.85), rng.uniform(0.93, 0.99)])
    if cpus == 1:
        busy = max(busy, 0.6)              # one CPU can't be cut
    return {
        'job': name, 'kind': kind, 'cpus': cpus,
        'ask_memory_mb': int(math.ceil(ask_mem / 64) * 64),
        'ask_time_minutes': max(1, int(math.ceil(ask_time))),
        'peak_mb': round(peak, 1), 'sigma_memory': round(sigma_m, 4),
        'elapsed_s': round(elapsed, 1), 'sigma_time': round(sigma_t, 4),
        'busy': round(busy, 3),
        # the replay's input growth per run (a third of jobs grow 0.5% a run)
        'growth': rng.choice([0.0, 0.0, 0.005]),
    }


def gen_history(out: Path, seed: int, pipelines: int, runs: int) -> Dict[str, Any]:
    """Write history.jsonl, truth.json and answer-key.csv for `pipelines` pipelines of
    `runs` runs each."""
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    truth: Dict[str, Any] = {'seed': seed, 'runs': runs, 'pipelines': {}}
    with open(out / 'history.jsonl', 'w') as f:
        for p in range(pipelines):
            name = f'e10-p{p:02d}'
            jobs = [_job_truth(rng, f'step{j}') for j in range(rng.randint(2, 4))]
            truth['pipelines'][name] = {'jobs': jobs}
            for r in range(runs):
                ts = 1_790_000_000 + p * 1_000_000 + r * 86400
                for j in jobs:
                    f.write(json.dumps(_one_run(rng, name, r, ts, j, 1.0)) + '\n')
    (out / 'truth.json').write_text(json.dumps(truth, indent=1) + '\n')
    write_key(truth, out / 'answer-key.csv')
    # the runner reads a generated folder's size from dag.json
    (out / 'dag.json').write_text(json.dumps({'jobs': sum(
        len(p['jobs']) for p in truth['pipelines'].values())}) + '\n')
    counts = {'over': 0, 'under': 0, 'right': 0}
    for pl in truth['pipelines'].values():
        for j in pl['jobs']:
            counts[j['kind']] += 1
    return {'pipelines': pipelines, 'runs': runs, 'jobs': counts}


def _one_run(rng: random.Random, pipeline: str, r: int, ts: float, j: Dict[str, Any],
             scale: float, ask: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One run of one job, as accounting reports it. `scale` grows the input; `ask` is
    what it asked for (default its manifest's)."""
    ask = ask or {'cpus': j['cpus'], 'memory_mb': j['ask_memory_mb'],
                  'time_minutes': j['ask_time_minutes']}
    peak = j['peak_mb'] * scale * math.exp(rng.gauss(0, j['sigma_memory']))
    elapsed = j['elapsed_s'] * scale * math.exp(rng.gauss(0, j['sigma_time']))
    state = 'COMPLETED'
    if peak > ask['memory_mb']:
        state, peak = 'OUT_OF_MEMORY', float(ask['memory_mb'])
        elapsed *= rng.uniform(0.2, 0.9)                 # killed part way
    elif ask.get('time_minutes') and elapsed > ask['time_minutes'] * 60:
        state, elapsed = 'TIMEOUT', ask['time_minutes'] * 60.0
    used_cpus = min(ask['cpus'], j['cpus'] * j['busy'] * math.exp(rng.gauss(0, 0.03)))
    return {'pipeline': pipeline, 'run': r, 'ts': ts, 'job': j['job'], 'state': state,
            'requested': dict(ask, partition='cpu'),
            'used': {'peak_mb': round(peak, 1), 'elapsed_s': round(elapsed, 1),
                     'cpu_s': round(used_cpus * elapsed, 1)},
            'queued_s': round(rng.uniform(5, 120), 1)}


def key_for(j: Dict[str, Any]) -> Dict[str, int]:
    """What a careful person would set for a job, from its true distribution."""
    mem = j['peak_mb'] * math.exp(Z95 * j['sigma_memory']) * 1.2
    mem = int(math.ceil(mem / 256) * 256)
    t = max(1, int(math.ceil(j['elapsed_s'] * math.exp(Z95 * j['sigma_time']) * 1.3 / 60)))
    cpus = j['cpus']
    if j['busy'] < 0.5 and cpus > 1:
        cpus = max(1, int(math.ceil(j['cpus'] * j['busy'] * math.exp(Z95 * 0.03) / 0.9)))
    return {'memory_mb': mem, 'time_minutes': t, 'cpus': cpus}


def write_key(truth: Dict[str, Any], path: Path) -> None:
    with open(path, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['pipeline', 'job', 'memory_mb', 'time_minutes', 'cpus'])
        for name, pl in truth['pipelines'].items():
            for j in pl['jobs']:
                k = key_for(j)
                w.writerow([name, j['job'], k['memory_mb'], k['time_minutes'], k['cpus']])


def read_key(path: Path) -> Dict[Tuple[str, str], Dict[str, int]]:
    with open(path) as f:
        return {(r['pipeline'], r['job']): {k: int(float(r[k])) for k in
                                            ('memory_mb', 'time_minutes', 'cpus')}
                for r in csv.DictReader(f)}


def read_history(folder: Path) -> Dict[str, List[Dict[str, Any]]]:
    """pipeline -> its rows, in run order."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    with open(Path(folder) / 'history.jsonl') as f:
        for line in f:
            row = json.loads(line)
            out.setdefault(row['pipeline'], []).append(row)
    return out


def pipeline_names(folder: Path) -> List[str]:
    return list(json.loads((Path(folder) / 'truth.json').read_text())['pipelines'])


# ── seff-report: what a person reads to write the answer key ────────────────────

def seff_report(folder: Path, pipelines: int = 10) -> str:
    """Per job, what `seff` would show over its runs: requested and peak memory, time
    used against the limit, CPU efficiency, and how runs ended."""
    hist = read_history(folder)
    lines = []
    for name in list(hist)[:pipelines]:
        lines.append(f'== {name}')
        by_job: Dict[str, List[Dict[str, Any]]] = {}
        for row in hist[name]:
            by_job.setdefault(row['job'], []).append(row)
        for job, rows in by_job.items():
            req = rows[-1]['requested']
            peaks = sorted(r['used']['peak_mb'] for r in rows)
            times = sorted(r['used']['elapsed_s'] for r in rows)
            eff = sorted(r['used']['cpu_s'] / max(1, r['used']['elapsed_s']) / req['cpus']
                         for r in rows)
            ended: Dict[str, int] = {}
            for r in rows:
                ended[r['state']] = ended.get(r['state'], 0) + 1
            lines.append(
                f"  {job}: {len(rows)} runs, {', '.join(f'{n} {s}' for s, n in ended.items())}\n"
                f"    memory  asked {req['memory_mb']} MB; peak median {_q(peaks, 50):.0f}, "
                f"p95 {_q(peaks, 95):.0f}, max {peaks[-1]:.0f} MB\n"
                f"    time    limit {req['time_minutes']} min; elapsed median "
                f"{_q(times, 50) / 60:.1f}, p95 {_q(times, 95) / 60:.1f}, "
                f"max {times[-1] / 60:.1f} min\n"
                f"    CPUs    {req['cpus']}; efficiency median {_q(eff, 50):.0%}")
    return '\n'.join(lines) + '\n'


def _q(sorted_vals: List[float], p: float) -> float:
    k = (len(sorted_vals) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


# ── loading a history into catena's run store ───────────────────────────────────

def _store(path):
    """A run store at a path, or at a URL (sqlite:///…, postgresql://…)."""
    from catena.store import RunStore, open_store
    if '://' in str(path):
        return open_store(str(path))                                 # type: ignore[arg-type]
    return RunStore(Path(path))


def add_run(store, pipeline: str, r: int, ts: float, rows: List[Dict[str, Any]],
            mode: str = 'suggest', tuned: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """One run of a pipeline in catena's run store, as catena records it after the jobs
    ended and accounting answered."""
    run_id = f'{pipeline}-r{r:03d}'
    tuned = tuned or {}
    store.add_run({'run_id': run_id, 'manifest': f'/lab/{pipeline}/catena.yml',
                   'pipeline': pipeline, 'submitted': ts, 'optimize': {'mode': mode},
                   'jobs': [{'name': row['job'], 'jobid': f'{r}{i:02d}', 'code': 'v1',
                             'requested': {**row['requested'],
                                           'memory_field': 'memory_per_node',
                                           **({'tuned': tuned[row['job']]}
                                              if row['job'] in tuned else {})}}
                            for i, row in enumerate(rows)]})
    for row in rows:
        start = ts + row['queued_s']
        store.set_details(run_id, row['job'], {
            'job_id': run_id, 'state': row['state'], 'submit_time': ts, 'start_time': start,
            'end_time': start + row['used']['elapsed_s'], 'partition': 'cpu',
            'usage': {'cpu_seconds': row['used']['cpu_s'],
                      'peak_memory_mb': row['used']['peak_mb'],
                      'elapsed_seconds': row['used']['elapsed_s']}})
        store.record_state(run_id, row['job'], row['state'])
    ok = all(row['state'] == 'COMPLETED' for row in rows)
    store.finish_run(run_id, 'COMPLETED' if ok else 'FAILED', ts + 3600)
    return run_id


def load_history(folder: Path, store_path: Path, pipelines: Optional[List[str]] = None,
                 runs: Optional[int] = None) -> int:
    """Put a generated history into a run store; returns how many runs."""
    store = _store(store_path)
    n = 0
    for name, rows in read_history(folder).items():
        if pipelines and name not in pipelines:
            continue
        by_run: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows:
            by_run.setdefault(row['run'], []).append(row)
        for r in sorted(by_run)[:runs]:
            add_run(store, name, r, by_run[r][0]['ts'], by_run[r])
            n += 1
    return n


# ── recommend: Insights against the answer key ──────────────────────────────────

KINDS = (('memory', 'memory_mb'), ('time', 'time_minutes'), ('cpus', 'cpus'))
#: the smallest difference that counts: values are whole steps of these (memory is
#: rounded to 256 MB, time limits are whole minutes, CPUs whole), so 3 minutes against 4
#: is one step, not 25% off
STEP = {'memory': 256, 'time': 1, 'cpus': 1}


def recommend(folder: Path, index: int, work: Path, key_path: Optional[Path] = None,
              tolerance: float = 0.1, kept_tolerance: float = 0.2) -> Dict[str, Any]:
    """Insights for pipeline `index` against the key: per value, recommended (or kept)
    against the key's."""
    from catena import insights
    name = pipeline_names(folder)[index]
    work.mkdir(parents=True, exist_ok=True)
    db = work / 'e10.db'
    if db.exists():
        db.unlink()
    load_history(folder, db, [name])
    store = _store(db)
    report = insights.pipeline_insights(store, name)
    key = read_key(key_path or Path(folder) / 'answer-key.csv')
    scored, misses, errors = [], 0, []
    for job in report['jobs']:
        want = key.get((name, job['job']))
        if want is None:
            continue
        recs = {r['kind']: r for r in job['recommendations'] if r['value'] is not None}
        for kind, field in KINDS:
            kept = kind not in recs
            got = job['requested'].get(field) if kept else recs[kind]['value']
            if got is None:
                continue
            err = abs(got - want[field]) / want[field]
            errors.append(err)
            allowed = kept_tolerance if kept else tolerance
            miss = abs(got - want[field]) > max(allowed * want[field], STEP[kind])
            misses += miss
            scored.append({'job': job['job'], 'kind': kind, 'insights': got, 'kept': kept,
                           'key': want[field], 'error': round(err, 4), 'miss': miss})
    (work / f'scored-{name}.json').write_text(json.dumps(scored, indent=1) + '\n')
    return {'misses': misses, 'values': len(scored),
            'error_max': round(max(errors), 4) if errors else None,
            'error_median': round(sorted(errors)[len(errors) // 2], 4) if errors else None,
            'pipeline': name, 'scored': scored}


# ── replay: one pipeline, many runs, one mode ───────────────────────────────────

def replay(folder: Path, index: int, mode: str, work: Path, runs: int = 50, warm: int = 10,
           seed: int = 10, jump_at: Optional[int] = None, limits: Optional[dict] = None
           ) -> Dict[str, Any]:
    """Replay pipeline `index` `runs` times in `mode` against a fresh store holding its
    first `warm` runs of history. With `jump_at`, the first job's input doubles from
    that run on (the jump step)."""
    from catena import insights
    from catena.models.job_manifest import OptimizeSpec
    from catena.runs import Run
    truth = json.loads((Path(folder) / 'truth.json').read_text())
    name = pipeline_names(folder)[index]
    jobs = truth['pipelines'][name]['jobs']
    work.mkdir(parents=True, exist_ok=True)
    db = work / f'replay-{mode}.db'
    if db.exists():
        db.unlink()
    load_history(folder, db, [name], runs=warm)
    store = _store(db)
    rng = random.Random(f'{seed}-{name}-replay')
    spec = OptimizeSpec(mode=mode)
    m = {'runs': runs, 'failures': 0, 'failures_after_tuning': 0, 'below_peak': 0,
         'mem_mbh': 0.0, 'over_mem_mbh': 0.0, 'over_manifest_mbh': 0.0, 'core_hours': 0.0,
         'tuned_jobs': 0,
         'paused': 0, 'restored': 0, 'recovered_next': 0}
    seen_peak: Dict[str, float] = {}
    for row in read_history(folder)[name]:
        if row['run'] < warm:
            seen_peak[row['job']] = max(seen_peak.get(row['job'], 0), row['used']['peak_mb'])
    failed_last: Dict[str, bool] = {}
    for n in range(warm, warm + runs):
        tuner = insights.Tuner(store, name, spec, limits=limits)
        rows, tuned = [], {}
        for j in jobs:
            opts = {'cpus_per_task': j['cpus'], 'memory_per_node': j['ask_memory_mb'],
                    'time_limit': j['ask_time_minutes']}
            opts, req = tuner.apply(j['job'], opts, 'v1')
            if req.get('tuned'):
                tuned[j['job']] = req['tuned']
                m['tuned_jobs'] += 1
                if req['memory_mb'] < seen_peak.get(j['job'], 0):
                    m['below_peak'] += 1
            scale = (1 + j['growth']) ** (n - warm)
            if jump_at is not None and j is jobs[0] and n >= warm + jump_at:
                scale *= 2
            ask = {'cpus': req['cpus'], 'memory_mb': req['memory_mb'],
                   'time_minutes': req['time_minutes']}
            row = _one_run(rng, name, n, 1_890_000_000 + n * 86400, j, scale, ask)
            rows.append(row)
            hours = row['used']['elapsed_s'] / 3600
            m['mem_mbh'] += ask['memory_mb'] * hours
            if j['kind'] == 'over':
                m['over_mem_mbh'] += ask['memory_mb'] * hours
                # what the manifest's own request would have been for the same run
                m['over_manifest_mbh'] += j['ask_memory_mb'] * hours
            m['core_hours'] += ask['cpus'] * hours
            if row['state'] == 'COMPLETED':
                seen_peak[j['job']] = max(seen_peak.get(j['job'], 0), row['used']['peak_mb'])
                if failed_last.get(j['job']):
                    m['recovered_next'] += 1
                failed_last[j['job']] = False
            else:
                m['failures'] += 1
                failed_last[j['job']] = True
                if req.get('tuned'):
                    m['failures_after_tuning'] += 1
        run_id = add_run(store, name, n, rows[0]['ts'], rows, mode, tuned)
        # what catena's refresh does when a job ends out of memory or time
        run = Run.load(run_id, store=store)
        for row in rows:
            if row['state'] in insights.FAILED_FOR:
                if insights.after_final(run, run.job(row['job']), row['state']):
                    m['restored'] += 1
    m['paused'] = sum(1 for t in store.tuning(name).values() if t['paused'])
    # memory over-askers asked for, against what their manifests ask (same runs): the
    # saving, paired within the pipeline (None when it has no over-asker)
    m['over_mem_ratio'] = (round(m['over_mem_mbh'] / m['over_manifest_mbh'], 4)
                           if m['over_manifest_mbh'] else None)
    for k in ('mem_mbh', 'over_mem_mbh', 'over_manifest_mbh', 'core_hours'):
        m[k] = round(m[k], 1)
    m['unhandled'] = max(0, m['failures_after_tuning'] - m['restored'])
    m['pipeline'] = name
    return m


def run_json(cmd: str, log: Path, env: Dict[str, str], timeout: float = 3600) -> Dict[str, Any]:
    """Run a step's command; its last line of output is the metrics as JSON."""
    import subprocess
    log.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(cmd, shell=True, executable='/bin/bash', env=env, capture_output=True,
                       text=True, timeout=timeout)
    log.write_text(f'$ {cmd}\n{p.stdout}{p.stderr}')
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {'note': f'exit {p.returncode}: {p.stderr.strip()[-300:]}'}


def rescore(run: Path, key_path: Path, tolerance: float = 0.1,
            kept_tolerance: float = 0.2) -> int:
    """Score a run's saved recommendations (results/recommend/*.json) against another
    answer key, and put the new `misses` in samples.jsonl in place of the old (the old
    file is kept as samples.jsonl.before-key). Returns the misses."""
    key = read_key(key_path)
    run = Path(run)
    by_pipeline: Dict[str, int] = {}
    for f in sorted((run / 'recommend').glob('*.json')):
        name, misses = f.stem, 0
        for row in json.loads(f.read_text()):
            field = dict(KINDS)[row['kind']]
            want = key.get((name, row['job']), {}).get(field)
            if want is None:
                continue
            allowed = kept_tolerance if row.get('kept') else tolerance
            misses += abs(row['insights'] - want) > max(allowed * want, STEP[row['kind']])
        by_pipeline[name] = misses
    samples = run / 'samples.jsonl'
    lines = samples.read_text().splitlines()
    backup = run / 'samples.jsonl.before-key'
    if not backup.exists():
        backup.write_text('\n'.join(lines) + '\n')
    names = sorted(by_pipeline)              # rep n is pipeline n (e10-p00, e10-p01, …)
    out = []
    for line in lines:
        r = json.loads(line) if line.strip() else None
        if (r and r.get('step') == 'recommend' and r.get('metric') == 'misses'
                and r.get('rep', -1) < len(names) and not r.get('warmup')):
            r['value'], r['key'] = by_pipeline[names[r['rep']]], str(key_path)
            line = json.dumps(r)
        out.append(line)
    samples.write_text('\n'.join(out) + '\n')
    return sum(by_pipeline.values())


# ── command line (the tools.toml commands call these) ───────────────────────────

def main(argv: List[str]) -> int:
    import argparse
    p = argparse.ArgumentParser(prog='python -m catena_bench.tuning')
    sub = p.add_subparsers(dest='cmd', required=True)
    q = sub.add_parser('recommend')
    q.add_argument('history'), q.add_argument('index', type=int), q.add_argument('work')
    q.add_argument('--key', default=None)
    q = sub.add_parser('replay')
    q.add_argument('history'), q.add_argument('index', type=int), q.add_argument('mode')
    q.add_argument('work')
    q.add_argument('--runs', type=int, default=50)
    q.add_argument('--warm', type=int, default=10)
    q.add_argument('--jump-at', type=int, default=None)
    a = p.parse_args(argv)
    if a.cmd == 'recommend':
        out = recommend(Path(a.history), a.index, Path(a.work),
                        Path(a.key) if a.key else None)
    else:
        out = replay(Path(a.history), a.index, a.mode, Path(a.work), a.runs, a.warm,
                     jump_at=a.jump_at)
    print(json.dumps(out))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
