# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
catena command line interface.

    catena plan   MANIFEST                 validate and show the DAG (no cluster needed)
    catena run    MANIFEST [--wait]        submit in dependency order
    catena status RUN_ID [--watch]         states of a recorded run
    catena runs                            recent runs
    catena show   RUN                      timeline, details, resource use
    catena events RUN [--job J]            everything that happened
    catena logs   RUN JOB [--err] [-f]     a job's output
    catena monitor [RUN]                   interactive terminal monitor
    catena serve  [--port 8765]            the HTTP API for catena-app and other tools
    catena session start|list|connect|stop code-server on the cluster
    catena lux inspect PATH                show a Lux object's manifest
    catena check --cluster PROFILE         test a cluster connection and API version
    catena login PROFILE                   store a Slurm token in the OS keychain
    catena logout PROFILE                  remove it
    catena version
"""
import argparse
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from rich import box
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

from . import __version__

console = Console()

STATE_STYLE = {
    'PENDING': 'yellow', 'CONFIGURING': 'yellow', 'RUNNING': 'cyan',
    'COMPLETING': 'cyan', 'COMPLETED': 'green', 'REUSED': 'dim green', 'SKIPPED': 'dim',
    'CANCELLED': 'magenta', 'FAILED': 'bold red', 'TIMEOUT': 'bold red',
    'OUT_OF_MEMORY': 'bold red', 'NODE_FAIL': 'bold red',
}
FAILED = {'FAILED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL', 'BOOT_FAIL',
          'DEADLINE', 'CANCELLED', 'PREEMPTED', 'SKIPPED'}


def styled(state: Optional[str]) -> str:
    if not state:
        return '[dim]—[/dim]'
    style = STATE_STYLE.get(state, 'white')
    return f'[{style}]{state}[/{style}]'


def deps_text(parents: Dict[str, List[str]], singleton: bool = False) -> str:
    parts = [f"{', '.join(names)} [dim]({dtype})[/dim]" for dtype, names in parents.items()]
    if singleton:
        parts.append('[dim]singleton[/dim]')
    return '\n'.join(parts) or '[dim]—[/dim]'


# ---------- commands ----------

def cmd_plan(args) -> int:
    from .jobs import Manifest
    manifest = Manifest(args.manifest, _submit=False, lux_root=args.lux_root,
                        cluster=getattr(args, 'cluster', None))
    try:
        dag = manifest.plan()
    except (ValueError, FileNotFoundError) as e:
        console.print(f'[bold red]✖ invalid manifest:[/bold red] {e}')
        return 1

    table = Table(title=f'catena plan · {Path(args.manifest).name}', box=box.SIMPLE_HEAVY,
                  title_justify='left')
    table.add_column('#', justify='right', style='dim')
    table.add_column('job', style='bold')
    table.add_column('script')
    table.add_column('after')
    table.add_column('inputs')
    table.add_column('outputs')
    for i, name in enumerate(dag.order(), 1):
        job = dag.get_job(name)
        table.add_row(
            str(i), name, str(job.job_script or '—'),
            deps_text(dag.parents(name), dag.nodes[name]['singleton']),
            '\n'.join(f'{k} ← {v}' for k, v in (job.inputs or {}).items()) or '[dim]—[/dim]',
            '\n'.join((job.outputs or {}).keys()) or '[dim]—[/dim]',
        )
    console.print(table)
    where = (f' · cluster [bold]{manifest.cluster_profile}[/bold]'
             + (' (remote)' if manifest.remote else ''))
    console.print(f'[green]✔[/green] {len(dag)} jobs, {dag.number_of_edges()} dependencies, '
                  f'no cycles{where} · lux root [cyan]{manifest.lux_root}[/cyan]')
    return 0


def tasks_text(row: dict) -> str:
    """'3/8 tasks · 1 failed' for a job array, else ''."""
    array = row.get('array') or {}
    count = array.get('count')
    if not count:
        return ''
    tasks = row.get('tasks') or []
    done = sum(1 for t in tasks if t.get('state') == 'COMPLETED')
    bad = sum(1 for t in tasks if t.get('state') in FAILED)
    running = sum(1 for t in tasks if t.get('state') == 'RUNNING')
    text = f' [dim]{done}/{count} tasks'
    if running:
        text += f' · {running} running'
    if bad:
        text += f'[/dim] [red]· {bad} failed[/red]'
        return text
    return text + '[/dim]'


def jobs_table(rows: List[dict], states: Dict[str, str], title: str) -> Table:
    table = Table(title=title, box=box.SIMPLE_HEAVY, title_justify='left')
    table.add_column('job', style='bold')
    table.add_column('slurm id', justify='right')
    table.add_column('after')
    table.add_column('state')
    for row in rows:
        table.add_row(row['name'], str(row.get('jobid') or '—'),
                      deps_text(row.get('depends_on') or {}),
                      styled(states.get(row['name'])) + tasks_text(row))
    return table


def watch(rows: List[dict], poll, title: str, interval: int) -> Dict[str, str]:
    """Live-refresh a table until poll() reports every job final."""
    states: Dict[str, str] = {}
    with Live(jobs_table(rows, states, title), console=console, refresh_per_second=4) as live:
        while True:
            states, finished = poll(states)
            live.update(jobs_table(rows, states, title))
            if finished:
                return states
            time.sleep(interval)


def summarize(states: Dict[str, str]) -> int:
    failed = [n for n, s in states.items() if s in FAILED]
    if failed:
        console.print(f'[bold red]✖ {len(failed)} job(s) did not complete:[/bold red] '
                      + ', '.join(failed))
        return 1
    console.print(f'[green]✔ all {len(states)} jobs completed[/green]')
    return 0


def _names(value: Optional[str]) -> Optional[List[str]]:
    """'a,b c' -> ['a', 'b', 'c']; None stays None."""
    if not value:
        return None
    return [n for part in value.split(',') for n in part.split() if n]


def cmd_run(args) -> int:
    from .jobs import Manifest
    if args.dry_run:
        return cmd_plan(args)
    if args.downstream and not args.only:
        console.print('[bold red]✖ --downstream needs --only (the jobs to start from)[/bold red]')
        return 1

    manifest = Manifest(args.manifest, _submit=False, run_id=args.run_id,
                        lux_root=args.lux_root, cluster=args.cluster,
                        only=_names(args.only), downstream=args.downstream,
                        from_run=args.from_run, partition=args.partition,
                        sample=args.sample)
    return _submit_and_show(manifest, args, 'catena run')


def cmd_retry(args) -> int:
    from .jobs import Manifest
    from .runs import RunNotFound
    try:
        run = load_run(args.run)
        manifest = Manifest.retry_of(run, manifest=args.manifest, run_id=args.run_id)
    except (RunNotFound, FileNotFoundError, ValueError) as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    return _submit_and_show(manifest, args, f'catena retry · from {run.run_id}')


def _submit_and_show(manifest, args, label: str) -> int:
    try:
        manifest.open()
        with console.status('submitting jobs…'):
            manifest.submit()
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    finally:
        manifest.close()

    record = manifest.run_record()
    title = f'{label} · {manifest.run_id}'
    data = f"{manifest.lux_root.rstrip('/')}/{manifest.run_id}"
    text = f'run [bold]{manifest.run_id}[/bold] · data in [cyan]{data}[/cyan]'
    if manifest.remote:
        text += (f' on {manifest.cluster_profile}\nlogs in [cyan]{manifest.log_dir}[/cyan] '
                 f'[dim]({manifest.run_id}.<job>.<id>.out)[/dim]')
    reused = [j for j in record['jobs'] if j.get('state') == 'REUSED']
    if reused:
        sources = sorted({j['reused_from'] for j in reused})
        text += (f"\n[dim]reusing outputs of[/dim] {', '.join(j['name'] for j in reused)} "
                 f"[dim]from[/dim] {', '.join(sources)}")
    console.print(Panel.fit(text, border_style='green'))
    if not args.wait:
        console.print(jobs_table(record['jobs'], {j['name']: j['state'] for j in reused}, title))
        console.print(f'[dim]follow with:[/dim] catena status {manifest.run_id} --watch')
        return 0

    run = manifest.run
    rows = list(record['jobs'])

    def poll(states):
        states = run.refresh()
        rows[:] = [j.row for j in run.jobs]          # array tasks as last seen
        return states, run.done

    states = summarize(watch(rows, poll, title, args.poll))
    console.print(f'[dim]details:[/dim] catena show {manifest.run_id}')
    return states


def load_run(ref: str):
    from .runs import Run
    return Run.load(ref)


def cmd_status(args) -> int:
    from .runs import RunNotFound
    try:
        run = load_run(args.run)
    except RunNotFound as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    rows = [j.row for j in run.jobs if j.jobid is not None]
    title = f"catena status · {run.run_id}"

    def poll(states):
        try:
            states = run.refresh()
        except Exception as e:
            console.print(f'[bold red]✖ {e}[/bold red]')
            return states, True
        rows[:] = [j.row for j in run.jobs if j.jobid is not None]
        return states, run.done

    if args.watch:
        return summarize(watch(rows, poll, title, args.poll))
    states, _ = poll({})
    console.print(jobs_table([j.row for j in run.jobs if j.jobid is not None], states, title))
    return 0


def cmd_cancel(args) -> int:
    from .runs import RunNotFound
    try:
        run = load_run(args.run)
    except RunNotFound as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    try:
        with console.status(f'cancelling run {run.run_id}…'):
            cancelled = run.cancel()
    except Exception as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    if cancelled:
        console.print(f'[yellow]■ cancelled {len(cancelled)} job(s):[/yellow] ' + ', '.join(cancelled))
    else:
        console.print('[dim]nothing to cancel: every job has finished[/dim]')
    return 0


def _when(ts) -> str:
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if ts else '—'


def _dur(seconds) -> str:
    if seconds is None:
        return '[dim]—[/dim]'
    seconds = int(round(seconds))
    if seconds < 60:
        return f'{seconds}s'
    if seconds < 3600:
        return f'{seconds // 60}m{seconds % 60:02d}s'
    return f'{seconds // 3600}h{(seconds % 3600) // 60:02d}m'


def cmd_runs(args) -> int:
    from .store import open_store
    runs = open_store().list_runs(args.limit)
    table = Table(title='recent catena runs', box=box.SIMPLE_HEAVY, title_justify='left')
    table.add_column('run id', style='bold')
    table.add_column('submitted')
    table.add_column('status')
    table.add_column('jobs', justify='right')
    table.add_column('cluster')
    table.add_column('manifest')
    for r in runs:
        table.add_row(r['run_id'], _when(r['submitted']),
                      styled(r['status']) if r['status'] != 'UNKNOWN' else '[dim]not checked[/dim]',
                      f"{r['completed'] or 0}/{r['job_count']}",
                      (r['cluster_profile'] or '') + (' (remote)' if r['remote'] else ''),
                      r['manifest'] or '')
    console.print(table if runs else '[dim]no runs recorded yet[/dim]')
    return 0


def cmd_insights(args) -> int:
    """Per job of a pipeline: requested against used over recent runs, and what to ask for
    next time (catena.insights)."""
    from . import insights
    from .store import _owner, open_store
    store = open_store()
    owner = _owner()
    if not args.pipeline:
        rows = store.pipelines(owner=owner)
        if args.json:
            print(json.dumps([{**r, 'name': insights.display_name(r['pipeline'])}
                              for r in rows], indent=1))
            return 0
        table = Table(title='pipelines', box=box.SIMPLE_HEAVY, title_justify='left')
        for col in ('name', 'runs', 'last run', 'pipeline'):
            table.add_column(col, justify='right' if col == 'runs' else 'left')
        for r in rows:
            table.add_row(insights.display_name(r['pipeline']), str(r['runs']),
                          _when(r['last_submitted']), r['pipeline'])
        console.print(table if rows else '[dim]no runs recorded yet[/dim]')
        return 0
    try:
        pipeline = insights.resolve(store, args.pipeline, owner=owner)
    except LookupError as e:
        console.print(f'[red]{e}[/red]')
        return 1
    try:
        if args.apply:
            kinds = args.only.split(',') if args.only else None
            out = insights.apply_recommendations(store, pipeline, args.apply, owner, kinds,
                                                 by=owner or 'cli')
            console.print(f"[green]✔[/green] {args.apply}: the next runs ask for "
                          + ', '.join(f'{k} {v}' for k, v in out.items())
                          + f" (until `catena insights {args.pipeline} --reset {args.apply}`)")
            return 0
        if args.reset:
            insights.reset(store, pipeline, args.reset, owner)
            console.print(f"[green]✔[/green] {args.reset}: back to the manifest's own values")
            return 0
        if args.resume:
            insights.resume(store, pipeline, args.resume, owner, by=owner or 'cli')
            console.print(f"[green]✔[/green] {args.resume}: tuning is on again")
            return 0
    except LookupError as e:
        console.print(f'[red]{e}[/red]')
        return 1
    report = insights.pipeline_insights(store, pipeline, owner=owner, window=args.window,
                                        job=args.job)
    if args.json:
        print(json.dumps(report, indent=1, default=str))
        return 0
    _print_insights(report)
    return 0


def _print_insights(report) -> None:
    p = report['settings']['percentile']
    console.print(f"[bold]{report['name']}[/bold]  optimize: {report['mode']}  "
                  f"[dim]last {report['runs']} runs · {report['pipeline']}[/dim]")
    table = Table(box=box.SIMPLE_HEAVY)
    for col in ('job', 'runs', 'memory MB (asked / peak)', 'time (limit / longest)',
                'CPUs (eff.)', 'wait p50', 'core-h', 'ended'):
        table.add_column(col)
    recs = []
    for j in report['jobs']:
        req, used = j['requested'], j['used']
        peak = (used['peak_memory_mb'] or {}).get('max')
        long = (used['elapsed_seconds'] or {}).get('max')
        eff = (used['cpu_efficiency'] or {}).get('p50')
        wait = (j['queue_wait_seconds'] or {}).get('p50')
        table.add_row(
            j['job'], str(j['runs']),
            f"{req.get('memory_mb') or '-'} / {peak:.0f}" if peak else f"{req.get('memory_mb') or '-'} / -",
            f"{req.get('time_minutes') or '-'} min / {_secs(long)}",
            f"{req.get('cpus') or '-'}" + (f" ({eff:.0%})" if eff is not None else ''),
            _secs(wait), f"{(j['core_hours'] or {}).get('total', 0):.1f}",
            ', '.join(f'{n} {k.lower()}' for k, n in j['endings'].items()))
        if j['tuning'] and j['tuning']['paused']:
            recs.append(f"[yellow]⏸[/yellow] {j['job']}: tuning paused, {j['tuning']['reason']}")
        for r in j['recommendations']:
            if r['value'] is None or r['kind'] == 'reuse':
                recs.append(f"[dim]·[/dim] {j['job']} {r['kind']}: {r['reason']}")
            else:
                cur = r['current'] if r['current'] is not None else 'not set'
                recs.append(f"[cyan]→[/cyan] {j['job']} {r['kind']}: {cur} → [bold]{r['value']}"
                            f"[/bold] {r['unit']}  [dim]{r['reason']}[/dim]"
                            + ('' if r['auto'] else ' [dim](suggestion)[/dim]'))
    console.print(table)
    if recs:
        console.print('[bold]recommendations[/bold]')
        for line in recs:
            console.print('  ' + line)
        if report['mode'] != 'auto':
            console.print(f"[dim]apply one with `catena insights {report['name']} --apply <job>`,"
                          f" or set `optimize: auto` in the manifest[/dim]")
    else:
        console.print(f'[dim]no recommendations: jobs ask for about what they use '
                      f'(p{p:g}), or have too few runs yet[/dim]')


def _secs(seconds) -> str:
    if seconds is None:
        return '-'
    seconds = int(seconds)
    return _dur(seconds) if seconds >= 60 else f'{seconds}s'


def _bar(start, end, t0, t1, width=30, style='cyan') -> str:
    if not (start and t0 and t1 and t1 > t0):
        return ''
    end = end or time.time()
    a = min(int((start - t0) / (t1 - t0) * width), width - 1)
    b = max(a + 1, int((end - t0) / (t1 - t0) * width))
    return ' ' * a + f'[{style}]' + '█' * min(b - a, width - a) + f'[/{style}]'


def cmd_show(args) -> int:
    from .runs import RunNotFound
    try:
        run = load_run(args.run)
        if not args.no_refresh:
            run.refresh()
    except RunNotFound as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    except Exception as e:
        console.print(f'[yellow]! could not refresh from the cluster: {e}[/yellow]')
    rows = run.timeline()
    r = run.record
    starts = [x['submitted'] for x in rows if x['submitted']]
    ends = [x['ended'] or time.time() for x in rows if x['started']]
    t0, t1 = (min(starts), max(ends)) if starts and ends else (None, None)

    console.print(Panel.fit(
        f"run [bold]{run.run_id}[/bold] · {styled(run.status)} · cluster "
        f"[bold]{r['cluster_profile']}[/bold]{' (remote)' if r['remote'] else ''}\n"
        f"submitted {_when(r['submitted'])}"
        + (f" · finished {_when(r['finished'])} · took {_dur(r['finished'] - r['submitted'])}"
           if r.get('finished') else '')
        + f"\nmanifest [dim]{r['manifest']}[/dim]\ndata [cyan]{r['lux_root'].rstrip('/')}/{run.run_id}[/cyan]"
        + (f"\ncode [cyan]{r['lux_root'].rstrip('/')}/_code/{r['code']['hash']}[/cyan] "
           f"[dim]({r['code']['files']} files, {r['code']['bytes'] / 1024 / 1024:.1f} MB)[/dim]"
           if r.get('code') else ''),
        border_style='green' if run.status == 'COMPLETED' else
        'red' if run.status == 'FAILED' else 'cyan'))

    table = Table(box=box.SIMPLE_HEAVY, title='timeline', title_justify='left')
    for col, kw in [('job', {'style': 'bold'}), ('state', {}), ('node', {}),
                    ('queued', {'justify': 'right'}), ('ran', {'justify': 'right'}),
                    ('exit', {'justify': 'right'}), ('cpu', {'justify': 'right'}),
                    ('peak mem', {'justify': 'right'}), ('', {})]:
        table.add_column(col, **kw)
    for x in rows:
        style = STATE_STYLE.get(x['state'] or '', 'cyan').replace('bold ', '')
        table.add_row(x['job'], styled(x['state']) + tasks_text(run.job(x['job']).row),
                      x['nodes'] or '[dim]—[/dim]',
                      _dur(x['queued_seconds']), _dur(x['run_seconds']),
                      '[dim]—[/dim]' if x['exit_code'] is None else str(x['exit_code']),
                      _dur(x['cpu_seconds']) if x['cpu_seconds'] is not None else '[dim]—[/dim]',
                      f"{x['peak_memory_mb']:.0f} MB" if x['peak_memory_mb'] else '[dim]—[/dim]',
                      _bar(x['started'], x['ended'], t0, t1, style=style))
    console.print(table)
    for job in run.jobs:
        d = job.stored_details() if job.array else None
        if not d or not d.array_tasks:
            continue
        params = (job.array or {}).get('params') or {}
        tasks = Table(box=box.SIMPLE, title=f'{job.name} · array tasks', title_justify='left')
        for col in ('task', 'state', 'exit', 'node', 'ran') + (('parameters',) if params else ()):
            tasks.add_column(col, justify='right' if col in ('task', 'exit', 'ran') else 'left')
        for t in d.array_tasks:
            p = params.get(str(t['index'])) or {}
            ran = (t['end_time'] - t['start_time']) if t.get('end_time') and t.get('start_time') else None
            cells = [str(t['index']), styled(t['state']),
                     '[dim]—[/dim]' if t.get('exit_code') is None else str(t['exit_code']),
                     t.get('nodes') or '[dim]—[/dim]', _dur(ran)]
            if params:
                cells.append(' '.join(f'{k}={v}' for k, v in p.items()))
            tasks.add_row(*cells)
        console.print(tasks)
    cpu = [x['cpu_seconds'] for x in rows if x['cpu_seconds'] is not None]
    if cpu:
        console.print(f'[dim]cpu time, all jobs:[/dim] {_dur(sum(cpu))}')
    else:
        console.print('[dim]resource use appears once Slurm accounting (slurmdbd) has the jobs[/dim]')
    return 0


def cmd_events(args) -> int:
    from .runs import RunNotFound
    try:
        run = load_run(args.run)
        if not args.no_refresh:
            run.refresh()
    except RunNotFound as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    except Exception as e:
        console.print(f'[yellow]! could not refresh from the cluster: {e}[/yellow]')
    events = run.events(args.job)
    if args.json:
        for e in events:
            print(json.dumps(e))
        return 0
    table = Table(title=f'events · {run.run_id}', box=box.SIMPLE_HEAVY, title_justify='left')
    table.add_column('time')
    table.add_column('job', style='bold')
    table.add_column('event')
    table.add_column('from', style='dim')
    table.add_column('details')
    for e in events:
        data = e['data'] or {}
        if e['kind'] == 'state_changed':
            text = f"{styled(data.get('from'))} → {styled(data.get('to'))}"
        else:
            text = ', '.join(f'{k}={v}' for k, v in data.items() if v not in (None, '', []))
        table.add_row(time.strftime('%H:%M:%S', time.localtime(e['ts'])) +
                      f".{int((e['ts'] % 1) * 1000):03d}",
                      e['job'] or '[dim]run[/dim]', e['kind'], e['source'], text)
    console.print(table)
    return 0


def cmd_logs(args) -> int:
    from .runs import RunNotFound
    from .lib.files import FileAccessError
    stream = 'err' if args.err else 'out'
    try:
        run = load_run(args.run)
        job = run.job(args.job)
        task = getattr(args, 'task', None)
        if args.follow:
            for chunk in job.follow(stream, poll=args.poll, task=task):
                sys.stdout.write(chunk)
                sys.stdout.flush()
            return 0
        text = job.logs(stream, task)
    except (RunNotFound, KeyError, FileAccessError) as e:
        console.print(f'[bold red]✖ {str(e).strip(chr(34))}[/bold red]')
        return 1
    if text is None:
        console.print(f'[yellow]no {stream} log yet[/yellow] [dim]({job.log_path(stream, task)})[/dim]')
        return 1
    sys.stdout.write(text)
    return 0


def cmd_lux(args) -> int:
    import lux
    try:
        meta = lux.read_manifest(args.path) if args.action == 'inspect' else lux.seal(args.path)
    except FileNotFoundError as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    console.print_json(json.dumps(meta))
    return 0


def cmd_check(args) -> int:
    from .lib.slurmrest import SlurmREST
    try:
        client = SlurmREST(args.cluster)
    except Exception as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    from .lib.credentials import CredentialError
    try:
        cred = client.credentials.credential()
    except CredentialError as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    console.print(f'[green]✔[/green] credentials: {_describe_credential(cred)}')
    with console.status(f'checking {args.cluster}…'):
        r = client.check()
    if not r['error']:
        console.print(f'[green]✔[/green] connected to {client.endpoint.describe()}')
    if r['error']:
        console.print(f'[bold red]✖ {args.cluster}: {r["error"]}[/bold red]')
        return 1
    for host, state in r['controllers']:
        console.print(f'[green]✔[/green] controller {host}: {state}')
    served = ', '.join(r['versions']) or 'none'
    if r['profile_version'] in r['versions']:
        console.print(f'[green]✔[/green] API v{r["profile_version"]} is served '
                      f'[dim](available: {served})[/dim]')
        return 0
    console.print(f'[bold red]✖ API v{r["profile_version"]} is not served.[/bold red] '
                  f'Set api_version to one of: {served}')
    return 1


def _describe_credential(cred) -> str:
    text = f'{cred.source}, Slurm user {cred.user}'
    if cred.expires_at:
        left = cred.expires_at - time.time()
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(cred.expires_at))
        if left < 3600:
            text += f', expires {when} [yellow](in {max(int(left // 60), 0)} min)[/yellow]'
        elif left < 86400:
            text += f', expires {when} [yellow](in {int(left // 3600)} h)[/yellow]'
        else:
            text += f', expires {when}'
    return text


def cmd_login(args) -> int:
    import getpass
    from .lib import credentials as creds
    from .lib.slurmrest import load_profile
    name = args.profile.split('@')[0]
    try:
        profile = load_profile(args.profile)
    except Exception as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    if args.stdin:
        token = sys.stdin.readline().strip()
    else:
        console.print(f'Paste a Slurm token for [bold]{name}[/bold] '
                      f'[dim](on the cluster: scontrol token lifespan=604800)[/dim]')
        token = getpass.getpass('token: ').strip()
    token = token.split('=', 1)[-1]      # accept the whole SLURM_JWT=... line
    try:
        claims = creds.jwt_claims(token)
        if claims.get('exp') and claims['exp'] <= time.time():
            raise creds.CredentialError('that token has already expired')
        creds.keychain_set(name, token)
    except creds.CredentialError as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1
    cred = creds.Credential(user=getattr(profile, 'user', None) or claims.get('sun') or '?',
                            token=token, expires_at=claims.get('exp'), source='keychain')
    console.print(f'[green]✔[/green] saved for {name}: {_describe_credential(cred)}')
    if (getattr(profile, 'auth', None) or 'scontrol') != 'token':
        console.print(f'[yellow]![/yellow] profile {name} uses auth: '
                      f'{getattr(profile, "auth", "scontrol")}; set [bold]auth: token[/bold] '
                      f'in its config to use this token')
    return 0


def cmd_logout(args) -> int:
    from .lib import credentials as creds
    name = args.profile.split('@')[0]
    if creds.keychain_delete(name):
        console.print(f'[green]✔[/green] removed the token for {name}')
        return 0
    console.print(f'no stored token for {name}')
    return 0


def cmd_monitor(args) -> int:
    try:
        from .tui import run_monitor
    except ImportError:
        console.print('[bold red]✖ catena monitor needs the monitor extra:[/bold red] '
                      'pip install "catena[monitor]"')
        return 1
    from .runs import RunNotFound
    try:
        return run_monitor(args.run, poll=args.poll)
    except RunNotFound as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1


def cmd_serve(args) -> int:
    try:
        import uvicorn
        from .server.app import (TokenAuthenticator, create_app, load_plugins,
                                 remove_discovery, write_discovery)
    except ImportError:
        console.print('[bold red]✖ catena serve needs the serve extra:[/bold red] '
                      'pip install "catena[serve]"')
        return 1
    import json as _json
    import secrets
    import socket
    token = None if args.no_auth else (args.token or secrets.token_urlsafe(24))
    if args.port == 0:                   # any free port (catena-app's sidecar)
        with socket.socket() as s:
            s.bind((args.host, 0))
            args.port = s.getsockname()[1]
    try:
        plugins = [] if args.no_plugins else load_plugins()
        # open the run store before serving: it applies pending migrations, or with
        # CATENA_MIGRATE=check refuses to start on a schema that's behind, rather than
        # failing every request once it is up
        from .store import open_store
        open_store()
        app = create_app(token=token, poll=args.poll, cors_origins=args.cors or None,
                         plugins=plugins)
    except Exception as e:
        console.print(f'[bold red]✖ catena serve: {e}[/bold red]')
        return 1
    single = isinstance(app.state.authenticator, TokenAuthenticator)
    if args.host not in ('127.0.0.1', 'localhost') and single and token is None:
        console.print('[bold red]✖ refusing to serve on a network address without a token[/bold red]')
        return 1
    try:
        found = write_discovery(args.host, args.port, token)
    except OSError as e:         # a read-only or root-owned ~/.catena (containers)
        found = f'nowhere ({e.strerror})'
    ready = None
    if args.ready_json:
        # one JSON line on stdout once the server accepts connections, for the
        # program that started it; logs go to stderr
        url = f'http://{args.host}:{args.port}'
        ready = {'event': 'ready', 'url': url, 'api': f'{url}/api/v1', 'token': token,
                 'version': __version__, 'plugins': [n for n, _ in plugins]}
    else:
        console.print(Panel.fit(
        f'catena serve [bold]{__version__}[/bold] on [cyan]http://{args.host}:{args.port}[/cyan]\n'
        f'API docs [cyan]http://{args.host}:{args.port}/api/v1/docs[/cyan]\n'
        + (f'plug-ins [bold]{", ".join(n for n, _ in plugins)}[/bold]\n' if plugins else '') +
        f'[dim]token and address for local clients in {found}[/dim]', border_style='cyan'))
    config = uvicorn.Config(app, host=args.host, port=args.port,
                            log_level=(args.log_level or 'info').lower(),
                            access_log=not args.ready_json)
    server = uvicorn.Server(config)
    if ready is not None:
        import threading

        def announce():
            while not server.started and not server.should_exit:
                time.sleep(0.05)
            if server.started:
                print(_json.dumps(ready), flush=True)
        threading.Thread(target=announce, daemon=True).start()
    watcher = None
    if args.watch > 0:
        # send webhooks of runs that end while nobody is watching them (one replica
        # of a team server at a time; see RunWatcher)
        from .notify import RunWatcher
        watcher = RunWatcher(interval=args.watch,
                             principal_for=app.state.authenticator.principal_for)
        watcher.start()
    try:
        server.run()
    finally:
        if watcher is not None:
            watcher.stop()
        remove_discovery(token)
    return 0


def cmd_session(args) -> int:
    from . import sessions
    try:
        if args.action == 'start':
            s = sessions.start_session(args.cluster, folder=args.folder, partition=args.partition,
                                       cpus=args.cpus, memory=args.memory, hours=args.hours,
                                       modules=args.module or None, account=args.account)
            console.print(f"[green]✔[/green] session [bold]{s['id']}[/bold] submitted as Slurm job "
                          f"{s['job_id']} (port {s['port']}) · password [bold]{s['password']}[/bold]\n"
                          f"[dim]when it's running:[/dim] catena session connect {s['id']}")
        elif args.action == 'list':
            table = Table(box=box.SIMPLE_HEAVY, title='code-server sessions', title_justify='left')
            for col in ('id', 'cluster', 'slurm id', 'state', 'node', 'port', 'folder'):
                table.add_column(col)
            for s in sessions.list_sessions():
                table.add_row(s['id'], s['cluster'], s['job_id'], styled(s['state']),
                              s.get('node') or '—', str(s['port']), s['folder'] or '~')
            console.print(table)
        elif args.action == 'connect':
            url = sessions.connect(args.id)
            console.print(f"[green]✔[/green] open [cyan]{url}[/cyan] · password "
                          f"[bold]{sessions.password_for(args.id) or '(see catena session start)'}[/bold]")
            if url.startswith('http://127.0.0.1'):
                console.print('[dim]ssh tunnel open; Ctrl-C closes it[/dim]')
                try:
                    while True:
                        time.sleep(3600)
                except KeyboardInterrupt:
                    pass
        elif args.action == 'stop':
            sessions.stop_session(args.id)
            console.print(f'[green]✔[/green] stopped session {args.id}')
    except (LookupError, RuntimeError, ValueError) as e:
        console.print(f'[bold red]✖ {str(e).strip(chr(34))}[/bold red]')
        return 1
    return 0


def cmd_gc(args) -> int:
    """Remove code snapshots that no recorded run uses."""
    import shutil
    from .store import open_store
    store = open_store()
    in_use = store.code_in_use()
    remote = store.remote_lux_roots()
    if args.lux_root and args.lux_root not in in_use:
        console.print(f"[bold red]✖ no recorded run uses {args.lux_root}; run catena gc where "
                      f"its runs were started, so it knows which snapshots are in use[/bold red]")
        return 1
    if args.lux_root in remote:
        console.print(f"[bold red]✖ {args.lux_root} is on a remote cluster; catena can't "
                      f"remove files there yet[/bold red]")
        return 1
    roots = [args.lux_root] if args.lux_root else sorted(r for r in in_use if r not in remote)
    recent = time.time() - 3600      # a run being submitted right now isn't recorded yet
    freed, removed = 0, 0
    for root in roots:
        code = Path(root) / '_code'
        if not code.is_dir():
            continue
        keep = in_use.get(root, set())
        for d in sorted(code.iterdir()):
            if not d.is_dir() or d.name.startswith('.') or d.name in keep \
                    or d.stat().st_mtime > recent:
                continue
            size = sum(f.stat().st_size for f in d.rglob('*') if f.is_file())
            console.print(f"{'would remove' if args.dry_run else 'removed'} {d} "
                          f"[dim]({size / 1024 / 1024:.1f} MB)[/dim]")
            if not args.dry_run:
                shutil.rmtree(d, ignore_errors=True)
            freed, removed = freed + size, removed + 1
    if remote and not args.lux_root:
        console.print(f"[dim]skipped {len(remote)} Lux root(s) on remote clusters[/dim]")
    console.print(f"{removed} snapshot(s), {freed / 1024 / 1024:.1f} MB"
                  f"{' would be freed' if args.dry_run else ' freed'}")
    return 0


def cmd_audit(args) -> int:
    """Who did what through catena serve (this machine's run store)."""
    from datetime import datetime
    from rich.table import Table
    from .audit import jsonl, parse_since, query
    try:
        rows = query(since=parse_since(args.since), actor=args.actor, action=args.action,
                     limit=args.limit)
    except ValueError as e:
        console.print(f"[bold red]✖ {e}[/bold red]")
        return 2
    if args.json:
        for line in jsonl(rows):
            sys.stdout.write(line)
        return 0
    if not rows:
        console.print("[dim]nothing recorded[/dim]")
        return 0
    t = Table(box=None, header_style='bold', pad_edge=False)
    for col in ('when', 'who', 'action', 'target', 'outcome', 'from'):
        t.add_column(col)
    for r in rows:
        style = {'denied': 'red', 'failed': 'yellow'}.get(r['outcome'] or '', '')
        t.add_row(datetime.fromtimestamp(r['ts']).strftime('%Y-%m-%d %H:%M:%S'),
                  r['actor'] or '', r['action'], r['target'] or '',
                  f"[{style}]{r['outcome']}[/{style}]" if style else (r['outcome'] or ''),
                  r['source'] or '')
    console.print(t)
    return 0


def cmd_migrate(args) -> int:
    """Bring the run store's schema up to date, or show or check where it stands.

    Opens the store without letting it migrate itself (mode 'off'), so --status and
    --check only read. A team server on Kubernetes runs `catena migrate` as a Job
    before the new version's replicas start, with CATENA_MIGRATE=check on them."""
    from datetime import datetime
    from . import migrations
    from .store import open_store
    with migrations.using_mode('off'):
        store = open_store()
    where = repr(store) if type(store).__name__ != 'RunStore' else f'sqlite {store.path}'
    if args.status:
        from rich.table import Table
        t = Table(box=None, header_style='bold', pad_edge=False)
        for col in ('component', 'version', 'migration', 'applied'):
            t.add_column(col)
        for m in migrations.status(store):
            when = (datetime.fromtimestamp(m['applied']).strftime('%Y-%m-%d %H:%M:%S')
                    if m['applied'] else '[yellow]pending[/yellow]')
            if m.get('unknown'):
                name = m['name'] + ' [dim](from a plug-in or a newer catena)[/dim]'
            else:
                name = m['name']
            t.add_row(m['component'], str(m['version']), name, when)
        console.print(f'[dim]run store: {where}[/dim]')
        console.print(t)
        return 0
    todo = migrations.pending(store)
    if args.check:
        for m in todo:
            console.print(f'pending: {m}')
        console.print(f"{len(todo)} migration(s) pending" if todo else 'up to date')
        return 1 if todo else 0
    for m in migrations.apply(store):
        console.print(f'[green]✔[/green] applied {m}')
    console.print(f'run store up to date [dim]({where})[/dim]')
    return 0


def cmd_mcp(args) -> int:
    """catena's tools for AI assistants (MCP over stdio)."""
    try:
        from .mcp import ApiError, main
    except ImportError as e:
        sys.stderr.write(f"catena mcp needs the mcp package: pip install 'catena[mcp]' ({e})\n")
        return 2
    try:
        return main(args.server, args.token)
    except ImportError as e:
        sys.stderr.write(f"catena mcp needs the mcp package: pip install 'catena[mcp]' ({e})\n")
        return 2
    except ApiError as e:
        sys.stderr.write(f"catena mcp: {e}\n")
        return 1


def cmd_version(args) -> int:
    console.print(f'catena [bold]{__version__}[/bold]')
    return 0


# ---------- entry point ----------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='catena',
                                     description='Language-agnostic DAGs of Slurm jobs.')
    parser.add_argument('--log-level', default=None, help='DEBUG, INFO, WARNING, ERROR')
    sub = parser.add_subparsers(dest='command', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--log-level', default=argparse.SUPPRESS,
                        help='DEBUG, INFO, WARNING, ERROR')

    p = sub.add_parser('plan', parents=[common], help='validate a manifest and show its DAG')
    p.add_argument('manifest')
    p.add_argument('--cluster', default=None, help="cluster profile to use instead of the manifest's")
    p.add_argument('--lux-root', default=None)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser('run', parents=[common], help='submit a manifest')
    p.add_argument('manifest')
    p.add_argument('--wait', action='store_true', help='watch until every job finishes')
    p.add_argument('--poll', type=int, default=10, help='seconds between polls')
    p.add_argument('--run-id', default=None)
    p.add_argument('--lux-root', default=None)
    p.add_argument('--dry-run', action='store_true', help='same as `catena plan`')
    p.add_argument('--cluster', default=None,
                   help="cluster profile to use instead of the manifest's (name or name@config.yml)")
    p.add_argument('--partition', default=None,
                   help="Slurm partition for every job that doesn't name its own")
    p.add_argument('--only', default=None, metavar='JOBS',
                   help='run only these jobs (comma-separated); jobs they need are reused '
                        'from --from-run')
    p.add_argument('--downstream', action='store_true',
                   help='with --only: also run every job that depends on them')
    p.add_argument('--from-run', default=None, metavar='RUN',
                   help="reuse outputs of this run (id, prefix, or 'latest' for this manifest) "
                        "for the jobs that don't run")
    p.add_argument('--sample', nargs='?', type=float, const=-1, default=None, metavar='MB',
                   help="when --from-run ran on a cluster and this run doesn't: copy a sample "
                        "of each output it reads, up to MB per output (default "
                        "$CATENA_SAMPLE_MAX_MB, else 64)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser('retry', parents=[common],
                       help='run again what failed in a run, reusing what completed')
    p.add_argument('run', help="run id, a unique prefix of it, or 'latest'")
    p.add_argument('--manifest', default=None,
                   help="the manifest's path, if it has moved since the run")
    p.add_argument('--run-id', default=None, help='id for the new run')
    p.add_argument('--wait', action='store_true', help='watch until every job finishes')
    p.add_argument('--poll', type=int, default=10, help='seconds between polls')
    p.set_defaults(func=cmd_retry)

    p = sub.add_parser('status', parents=[common], help='show the state of a recorded run')
    p.add_argument('run', help="run id, a unique prefix of it, or 'latest'")
    p.add_argument('--watch', action='store_true')
    p.add_argument('--poll', type=int, default=10)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('cancel', parents=[common], help='cancel every unfinished job of a run')
    p.add_argument('run', help="run id, a unique prefix of it, or 'latest'")
    p.set_defaults(func=cmd_cancel)

    p = sub.add_parser('runs', parents=[common], help='list recent runs')
    p.add_argument('--limit', type=int, default=20)
    p.set_defaults(func=cmd_runs)

    p = sub.add_parser('insights', parents=[common],
                       help='requested against used per job of a pipeline, and recommendations')
    p.add_argument('pipeline', nargs='?',
                   help="a pipeline's name or manifest (none: list the pipelines with runs)")
    p.add_argument('--job', default=None, help='only this job')
    p.add_argument('--window', type=int, default=None,
                   help="how many recent runs to look at (default: the manifest's, else 20)")
    p.add_argument('--json', action='store_true')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--apply', metavar='JOB',
                   help="ask for JOB's recommended memory, time and CPUs from the next run on")
    g.add_argument('--reset', metavar='JOB', help="back to the manifest's own values for JOB")
    g.add_argument('--resume', metavar='JOB',
                   help='turn tuning back on for JOB after a failure paused it')
    p.add_argument('--only', metavar='KINDS', help='with --apply: memory, time, cpus (comma-separated)')
    p.set_defaults(func=cmd_insights)

    p = sub.add_parser('show', parents=[common], help='timeline, details and resource use of a run')
    p.add_argument('run', help="run id, a unique prefix of it, or 'latest'")
    p.add_argument('--no-refresh', action='store_true', help="don't ask the cluster, show what's stored")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser('events', parents=[common], help='everything that happened in a run')
    p.add_argument('run')
    p.add_argument('--job', default=None, help='only this job')
    p.add_argument('--json', action='store_true', help='one JSON object per line')
    p.add_argument('--no-refresh', action='store_true')
    p.set_defaults(func=cmd_events)

    p = sub.add_parser('logs', parents=[common], help="a job's output")
    p.add_argument('run')
    p.add_argument('job')
    p.add_argument('--err', action='store_true', help='stderr instead of stdout')
    p.add_argument('--follow', '-f', action='store_true', help='keep printing until the job ends')
    p.add_argument('--task', type=int, help="a job array's task (default: the first that failed, else the first)")
    p.add_argument('--poll', type=float, default=2.0)
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser('monitor', parents=[common], help='interactive terminal monitor of a run')
    p.add_argument('run', nargs='?', default='latest', help="run id, prefix or 'latest' (default)")
    p.add_argument('--poll', type=float, default=5.0, help='seconds between cluster polls')
    p.set_defaults(func=cmd_monitor)

    p = sub.add_parser('serve', parents=[common], help='run the HTTP API (catena-app, VS Code, other tools)')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--token', default=None, help='bearer token (default: a new random one)')
    p.add_argument('--no-auth', action='store_true', help='no token (local testing only)')
    p.add_argument('--poll', type=float, default=5.0, help='seconds between cluster polls for live updates')
    p.add_argument('--cors', action='append', help='allowed browser origin (repeatable)')
    p.add_argument('--ready-json', action='store_true',
                   help='print one JSON line (url, token, version) once the server is up, '
                        'and nothing else on stdout (for catena-app)')
    p.add_argument('--no-plugins', action='store_true',
                   help="don't load installed plug-ins (catena-enterprise and others)")
    p.add_argument('--watch', type=float, default=60.0, metavar='SECONDS',
                   help='check unfinished runs that have webhooks this often, so they are '
                        'sent when the run ends (default 60; 0 turns it off)')
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser('session', parents=[common], help='code-server sessions on the cluster')
    ssub = p.add_subparsers(dest='action', required=True)
    q = ssub.add_parser('start', parents=[common], help='start code-server as a Slurm job')
    q.add_argument('cluster')
    q.add_argument('--folder', default=None)
    q.add_argument('--partition', default=None)
    q.add_argument('--account', default=None)
    q.add_argument('--cpus', type=int, default=2)
    q.add_argument('--memory', default='4G')
    q.add_argument('--hours', type=float, default=4)
    q.add_argument('--module', action='append', help='module to load (repeatable)')
    ssub.add_parser('list', parents=[common], help='sessions and their state')
    for name, help_ in (('connect', 'URL to open (an ssh tunnel for remote profiles)'),
                        ('stop', 'cancel the session')):
        q = ssub.add_parser(name, parents=[common], help=help_)
        q.add_argument('id')
    p.set_defaults(func=cmd_session)

    p = sub.add_parser('lux', parents=[common], help='inspect or seal Lux data objects')
    p.add_argument('action', choices=['inspect', 'seal'])
    p.add_argument('path')
    p.set_defaults(func=cmd_lux)

    p = sub.add_parser('check', parents=[common], help='test the connection to a cluster')
    p.add_argument('--cluster', required=True, help='cluster profile name (name@config.yml also works)')
    p.set_defaults(func=cmd_check)

    p = sub.add_parser('login', parents=[common], help='store a Slurm token for a cluster profile in the OS keychain')
    p.add_argument('profile', help='cluster profile name (name@config.yml also works)')
    p.add_argument('--stdin', action='store_true', help='read the token from standard input')
    p.set_defaults(func=cmd_login)

    p = sub.add_parser('logout', parents=[common], help='remove the stored token of a cluster profile')
    p.add_argument('profile')
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser('gc', parents=[common], help='remove code snapshots no recorded run uses')
    p.add_argument('--lux-root', help='only this Lux root')
    p.add_argument('--dry-run', action='store_true', help='list what would be removed')
    p.set_defaults(func=cmd_gc)

    p = sub.add_parser('audit', parents=[common], help='who did what through catena serve')
    p.add_argument('--since', default='7d', help='7d (default), 12h, an epoch time or a date')
    p.add_argument('--actor', help='only this user')
    p.add_argument('--action', help='an action (runs.cancel) or an area (runs, clusters)')
    p.add_argument('--limit', type=int, default=1000)
    p.add_argument('--json', action='store_true', help='JSON lines, oldest first (for a SIEM)')
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser('migrate', parents=[common],
                       help="bring the run store's schema up to date (before an upgrade)")
    g = p.add_mutually_exclusive_group()
    g.add_argument('--status', action='store_true', help='list migrations, applied and pending')
    g.add_argument('--check', action='store_true', help='exit 1 if any are pending; change nothing')
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser('mcp', parents=[common],
                       help="catena's tools for AI assistants (Model Context Protocol, stdio)")
    p.add_argument('--server', help='a catena server (default: this machine; $CATENA_SERVER_URL)')
    p.add_argument('--token', help='its API token or sign-in token ($CATENA_SERVER_TOKEN)')
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser('version', parents=[common], help='print the catena version')
    p.set_defaults(func=cmd_version)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    from .lib.log import setup
    setup(level=args.log_level)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
