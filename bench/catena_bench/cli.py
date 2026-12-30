# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""catena-bench: the catena test plan as code.

    catena-bench env --exp E2 --tier nightly        open a results folder, print its path
    catena-bench gen dag --seed 2 --shape chain:50,wide:1000 --out /lab/e2
    catena-bench run E2 --out $RUN [--step submit] [--tools sbatch,catena] [--reps 5]
                        [--prepare] [--dry-run] [--set name=value] [--name value]
    catena-bench check E2 $RUN                      judge the pass rules -> summary.md
    catena-bench collect $RUN                       samples.jsonl -> samples.parquet
    catena-bench load --pending 5000 [--remove]     held background jobs (E2)
    catena-bench gen array --seed 5 --tasks 100,1000 --kinds count,sweep --out /lab/e5
    catena-bench probe --run e5-big --every 10      time catena show and the API (E5)
    catena-bench list                               experiments, steps and tools

The lab procedures in the test plan booklet (papers/testplan, sections/procedures) use
these commands as written. Commands the procedures name that arrive with a later
experiment say so, with the Linear issue that brings them, instead of failing oddly.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .spec import EXPERIMENTS, SpecError, TIERS, load_experiment, load_lab, load_tools

# Commands in the booklet's procedures that come with the experiment that needs them.
PLANNED = {
    'cloud': 'the paid 0.9 runs (CycleCloud and AKS). They create Azure resources, so they '
             'arrive only once the maintainer has agreed to the spend',
    'lease': 'E7 (C-156)',
    'canaries': 'E8 (0.11)', 'rolematrix': 'E8 (0.11)', 'mcp-probe': 'E8 (0.11)',
    'submit': 'E7 (C-156)',
}
PLANNED_GEN: Dict[str, str] = {}


def split_extra(extra: List[str]) -> Dict[str, str]:
    """Unknown `--name value` pairs become template values, as `--set name=value` would:
    the booklet writes `--shape wide:1000 --minutes 10`, and those reach the step."""
    sets, i = {}, 0
    while i < len(extra):
        arg = extra[i]
        if not arg.startswith('--'):
            raise SystemExit(f'unexpected argument {arg!r}')
        name = arg[2:].replace('-', '_')
        if '=' in name:
            name, value = name.split('=', 1)
            i += 1
        elif i + 1 < len(extra) and not extra[i + 1].startswith('--'):
            value = extra[i + 1]
            i += 2
        else:
            value = 'true'
            i += 1
        sets[name] = value
    return sets


def parse_sets(pairs: List[str]) -> Dict[str, str]:
    out = {}
    for p in pairs or []:
        k, sep, v = p.partition('=')
        if not sep:
            raise SystemExit(f'--set needs name=value, not {p!r}')
        out[k.strip()] = v
    return out


def cmd_env(args) -> int:
    from .env import open_run
    lab = load_lab(args.tier, args.experiments)
    exp = load_experiment(args.exp, args.tier, args.experiments)
    print(open_run(exp, args.tier, lab))
    return 0


def cmd_gen(args, extra: Dict[str, str]) -> int:
    if args.what in PLANNED_GEN:
        return planned(f'gen {args.what}', PLANNED_GEN[args.what])
    from .gen import gen_arrays, gen_dags
    from . import handoff, reuse, tuning
    if args.what == 'history':
        if not args.out:
            raise SystemExit('gen history needs --out')
        info = tuning.gen_history(Path(args.out), args.seed, args.pipelines, args.runs)
        print(f"{info['pipelines']} pipelines of {info['runs']} runs; jobs that over-ask "
              f"{info['jobs']['over']}, under-ask {info['jobs']['under']}, about right "
              f"{info['jobs']['right']}", file=sys.stderr)
        folders = [Path(args.out)]
    elif args.what == 'lux':
        if not args.out:
            raise SystemExit('gen lux needs --out')
        langs = handoff.available_langs() if args.langs == 'auto' else args.langs.split(',')
        out = Path(args.out)
        handoff.write_pipelines(out, args.rows, args.seed, langs)
        handoff.write_parts(out, int(args.tasks or 20))
        handoff.write_contract(out)
        folders = [out]
    elif args.what == 'reuse':
        if not args.shape or not args.out:
            raise SystemExit('gen reuse needs --shape and --out')
        folders = reuse.gen_pipelines(args.shape.split(','), args.seed, Path(args.out))
    elif args.what == 'repos':
        if not args.out:
            raise SystemExit('gen repos needs --out')
        shapes = (args.repos or ','.join(reuse.REPO_SHAPES)).split(',')
        folders = list(reuse.gen_repos(Path(args.out), args.seed, shapes).values())
    elif args.what == 'array':
        if not args.tasks or not args.out:
            raise SystemExit('gen array needs --tasks and --out')
        folders = gen_arrays([int(x) for x in args.tasks.split(',')], args.seed, Path(args.out),
                             kinds=args.kinds.split(','), fail=args.fail, sleep=args.sleep,
                             parallel=args.parallel, formats=args.formats.split(','))
    else:
        if not args.shape or not args.out:
            raise SystemExit('gen dag needs --shape and --out')
        folders = gen_dags(args.shape.split(','), args.seed, Path(args.out), job=args.job,
                           formats=args.formats.split(','))
    for f in folders:
        print(f)
    return 0


def cmd_seed_store(args, extra: Dict[str, str]) -> int:
    """E6: fill run stores with seeded history, one per store and size."""
    from . import api
    for target in args.stores.split(','):
        kind, _, where = target.partition(':')
        for size in args.runs.split(','):
            n = api.size_of(size)
            if kind == 'sqlite':
                url = where.replace('{runs}', str(n)) if '{runs}' in where else \
                    (where if len(args.runs.split(',')) == 1 else f'{where}.{n}')
            elif kind.startswith('postgres'):
                url = api.store_url('postgres', str(n), {'postgres': target})
            else:
                raise SystemExit(f'unknown store {target!r}: use sqlite:PATH or postgresql://...')
            print(f'{kind} {n:,} runs:', file=sys.stderr)
            out = api.seed_store(url, n, args.events, args.seed,
                                 echo=lambda s: print(s, file=sys.stderr))
            print(json.dumps({'store': kind, 'url': _safe(url), **out}))
    return 0


def _safe(url: str) -> str:
    """A store URL without its password, for printing."""
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)
    if u.password:
        u = u._replace(netloc=f'{u.username}:***@{u.hostname}' + (f':{u.port}' if u.port else ''))
    return urlunsplit(u)


def cmd_slowest(args, extra: Dict[str, str]) -> int:
    """E6: the plans of the store queries behind the runs list and a run's detail."""
    from . import api
    print('\n'.join(api.explain(args.store)))
    return 0


def cmd_hashes(args, extra: Dict[str, str]) -> int:
    """E4: the same files must give the same snapshot hash on every machine."""
    from .reuse import compare_hashes
    lines = compare_hashes(Path(args.a), Path(args.b))
    print('\n'.join(lines))
    return 1 if any(l.endswith(('DIFFERENT', 'only one side')) for l in lines[1:]) else 0


def cmd_run(args, extra: Dict[str, str]) -> int:
    from .env import open_run, read_manifest
    from .runner import Runner
    sets = {**extra, **parse_sets(args.set)}
    if args.out:
        out = Path(args.out)
        tier = read_manifest(out).get('tier', args.tier or 'change')
    else:
        tier = args.tier or 'change'
    lab = load_lab(tier, args.experiments)
    exp = load_experiment(args.exp, tier, args.experiments)
    if not args.out:
        out = open_run(exp, tier, lab)
        print(f'results: {out}', file=sys.stderr)
    runner = Runner(exp, lab, load_tools(args.experiments), out, sets=sets,
                    dry_run=args.dry_run, keep=args.keep,
                    echo=lambda s: print(s, file=sys.stderr))
    if args.prepare:
        runner.prepare(args.step.split(',') if args.step else None)
    steps = args.step.split(',') if args.step else None
    tools = args.tools.split(',') if args.tools else None
    return runner.run(steps, tools, args.reps)


def cmd_check(args, extra: Dict[str, str]) -> int:
    from .check import write
    from .env import read_manifest
    if getattr(args, 'answer_key', None):
        from .tuning import rescore
        n = rescore(Path(args.run), Path(args.answer_key))
        print(f'scored against {args.answer_key}: {n} values off the key', file=sys.stderr)
    tier = read_manifest(Path(args.run)).get('tier', 'change')
    exp = load_experiment(args.exp, tier, args.experiments)
    verdicts, md = write(exp, Path(args.run))
    print(md)
    return 1 if any(v.verdict == 'fail' for v in verdicts) else 0


def cmd_seff_report(args, extra: Dict[str, str]) -> int:
    from .tuning import seff_report
    print(seff_report(Path(args.history), args.pipelines), end='')
    return 0


def cmd_load_history(args, extra: Dict[str, str]) -> int:
    from .tuning import load_history
    n = load_history(Path(args.history), args.store)
    print(f'{n} runs loaded into {args.store}', file=sys.stderr)
    return 0


def cmd_collect(args, extra: Dict[str, str]) -> int:
    from .collect import collect
    print(collect(Path(args.run)))
    return 0


def cmd_load(args, extra: Dict[str, str]) -> int:
    """Background load: held jobs named cbload_*, left out of every count."""
    from . import slurm
    if args.remove:
        slurm.remove_load()
        print('background load cancelled', file=sys.stderr)
        return 0
    n = slurm.add_load(args.pending, args.partition)
    print(f'{n} held jobs pending as background load (remove with: catena-bench load --remove)',
          file=sys.stderr)
    return 0 if n == args.pending else 1


def cmd_probe(args, extra: Dict[str, str]) -> int:
    """Time catena show and the API on a run every --every seconds, until Ctrl-C or
    --minutes; append the timings to $RUN/samples.jsonl as step `probe`."""
    import threading
    from .probes import probe_run
    from .runner import Writer
    stop = threading.Event()
    if args.minutes:
        threading.Timer(args.minutes * 60, stop.set).start()
    try:
        out = probe_run(args.run, args.every, stop, calls=args.calls.split(','),
                        values={'server': args.server, 'server_token': args.token})
    except KeyboardInterrupt:
        stop.set()
        return 1
    if args.out:
        from .env import read_manifest
        m = read_manifest(Path(args.out))
        w = Writer(Path(args.out) / 'samples.jsonl', m.get('experiment', '?'), m.get('tier', '?'))
        w.sample('probe', 'catena', {'run': args.run}, 0, False, out)
    for k, v in out.items():
        print(f'{k}: {len(v)} calls, median {sorted(v)[len(v) // 2]:.3f} s, max {max(v):.3f} s')
    return 0


def cmd_list(args, extra: Dict[str, str]) -> int:
    tools = load_tools(args.experiments)
    for path in sorted(Path(args.experiments).glob('e[0-9]*.toml')):
        exp = load_experiment(path.stem, 'change', args.experiments)
        print(f'{exp.id:<4} {exp.title}')
        for s in exp.steps:
            print(f"     {s.id:<16} {', '.join(s.tools)}"
                  f"{'  [' + ', '.join(s.tiers) + ']' if s.tiers else ''}")
    print('\ntools: ' + ', '.join(sorted(tools)))
    return 0


def planned(name: str, when: str) -> int:
    print(f'catena-bench {name} is not written yet: it comes with {when}.', file=sys.stderr)
    return 2


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='catena-bench', description=__doc__.split('\n')[0])
    p.add_argument('--version', action='version', version=f'catena-bench {__version__}')
    p.add_argument('--experiments', type=Path, default=EXPERIMENTS,
                   help='folder with lab.toml, tools.toml and eNN.toml')
    sub = p.add_subparsers(dest='command', required=True)

    q = sub.add_parser('env', help='open a results folder and record the cluster')
    q.add_argument('--exp', required=True)
    q.add_argument('--tier', default='change', choices=TIERS)

    q = sub.add_parser('gen', help='generate seeded pipelines')
    q.add_argument('what', choices=['dag', 'array', 'reuse', 'repos', 'lux', 'history',
                                    *PLANNED_GEN],
                   help='dag: E1/E2 pipelines; array: E5; reuse: E4 pipelines with '
                        'outputs; repos: E4 repository shapes; lux: E3 type matrix; '
                        'history: E10 run histories')
    q.add_argument('--pipelines', type=int, default=30, help='pipelines (gen history)')
    q.add_argument('--runs', type=int, default=50, help='runs of each (gen history)')
    q.add_argument('--repos', help="small, project-40m, stray-data, ignored (gen repos)")
    q.add_argument('--tasks', help='array sizes (comma-separated) for gen array; the '
                                   "parts array's size for gen lux")
    q.add_argument('--rows', type=int, default=10000, help='rows of the type matrix (gen lux)')
    q.add_argument('--langs', default='auto', help='legs beside Python: polars, pandas, r, '
                                                   'julia (gen lux; auto: what is installed)')
    q.add_argument('--matrix', default='all', help='(gen lux: always all)')
    q.add_argument('--kinds', default='count', help='count, sweep (gen array)')
    q.add_argument('--fail', default='1%', help='share of tasks that fail (gen array)')
    q.add_argument('--sleep', default='1-30', help='seconds each task sleeps, lo-hi (gen array)')
    q.add_argument('--parallel', type=int, help='array_parallel / %%N throttle (gen array)')
    q.add_argument('--seed', type=int, default=0)
    q.add_argument('--shape', help='chain:N, fan:AxB, layers:LxW, wide:N (comma-separated)')
    q.add_argument('--job', default='true', help='what every job runs')
    q.add_argument('--formats', default='catena,sbatch,snakemake,nextflow')
    q.add_argument('--out')

    q = sub.add_parser('run', help="run an experiment's steps")
    q.add_argument('exp')
    q.add_argument('--out', help='results folder from `env` (default: open a new one)')
    q.add_argument('--tier', choices=TIERS, help='when --out is not given (default change)')
    q.add_argument('--step', help='only these steps (comma-separated)')
    q.add_argument('--tools', help='only these tools (comma-separated)')
    q.add_argument('--reps', type=int, help="measured repetitions (default: the step's)")
    q.add_argument('--set', action='append', metavar='NAME=VALUE', default=[])
    q.add_argument('--prepare', action='store_true', help="generate the experiment's data first")
    q.add_argument('--dry-run', action='store_true', help='print every command, run nothing')
    q.add_argument('--keep', action='store_true', help="keep each run's work folder")
    q.add_argument('--order', default='ABAB', help='interleaving (only ABAB is supported)')

    q = sub.add_parser('check', help='judge a run against the pass rules')
    q.add_argument('exp')
    q.add_argument('run')
    q.add_argument('--answer-key', help="E10: score the saved recommendations against this "
                                        "key (pipeline,job,memory_mb,time_minutes,cpus) first")

    q = sub.add_parser('seff-report', help="what seff shows per job of a history (E10)")
    q.add_argument('history')
    q.add_argument('--pipelines', type=int, default=10)

    q = sub.add_parser('load-history', help='put a generated history in a run store (E10)')
    q.add_argument('history')
    q.add_argument('--store', required=True, help='a path, sqlite:///… or postgresql://…')

    q = sub.add_parser('collect', help='samples.jsonl -> samples.parquet')
    q.add_argument('run')

    q = sub.add_parser('load', help='hold N pending jobs as background load (E2)')
    q.add_argument('--pending', type=int, default=5000)
    q.add_argument('--partition')
    q.add_argument('--user', help="ignored: the load is the current user's (as the harness)")
    q.add_argument('--remove', action='store_true', help='cancel the background load')

    q = sub.add_parser('probe', help="time catena show and the API on a run (E5)")
    q.add_argument('--run', required=True)
    q.add_argument('--every', type=float, default=10)
    q.add_argument('--calls', default='run,graph,show')
    q.add_argument('--minutes', type=float, help='stop after this long (default: Ctrl-C)')
    q.add_argument('--server', help='catena serve address (default: ~/.catena/serve.json)')
    q.add_argument('--token', help="the server's token (default: ~/.catena/serve.json)")
    q.add_argument('--out', help='results folder to add the timings to')

    q = sub.add_parser('seed-store', help='fill run stores with seeded history (E6)')
    q.add_argument('--seed', type=int, default=6)
    q.add_argument('--runs', required=True, help='sizes, e.g. 10000,100000 or 10k,100k')
    q.add_argument('--events', type=int, default=30, help='events a run, about')
    q.add_argument('--stores', required=True,
                   help='sqlite:PATH and/or postgresql://... (comma-separated); a SQLite '
                        'path may hold {runs}')

    q = sub.add_parser('slowest', help="query plans of the API's store queries (E6)")
    q.add_argument('--store', required=True, help='a store path or postgresql://... URL')
    q.add_argument('--top', type=int, default=3, help='(all three queries are shown)')
    q.add_argument('--explain', action='store_true', help='(always on)')

    q = sub.add_parser('hashes', help="compare two machines' snapshot hashes (E4)")
    q.add_argument('a', help='a results folder (or its hashes.json)')
    q.add_argument('b', help='the other machine\'s')

    sub.add_parser('list', help='experiments, steps and tools')
    for name in PLANNED:
        sub.add_parser(name, help=f'(comes with {PLANNED[name]})', add_help=False)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in PLANNED:
        return planned(argv[0], PLANNED[argv[0]])
    args, rest = parser().parse_known_args(argv)
    extra = split_extra(rest) if args.command in ('run', 'gen') else {}
    if rest and args.command not in ('run', 'gen'):
        parser().error(f"unrecognized arguments: {' '.join(rest)}")
    if args.command == 'run' and args.order != 'ABAB':
        raise SystemExit('only --order ABAB is supported: every repetition runs each tool once')
    try:
        if args.command == 'env':
            return cmd_env(args)
        return {'gen': cmd_gen, 'run': cmd_run, 'check': cmd_check, 'collect': cmd_collect,
                'list': cmd_list, 'load': cmd_load, 'probe': cmd_probe,
                'hashes': cmd_hashes, 'seed-store': cmd_seed_store,
                'slowest': cmd_slowest, 'seff-report': cmd_seff_report,
                'load-history': cmd_load_history}[args.command](args, extra)
    except SpecError as e:
        print(f'catena-bench: {e}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
