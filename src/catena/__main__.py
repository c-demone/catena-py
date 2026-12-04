# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
catena command line interface.

    catena plan   MANIFEST                 validate and show the DAG (no cluster needed)
    catena run    MANIFEST [--wait]        submit in dependency order
    catena status RUN_ID [--watch]         states of a recorded run
    catena runs                            recent runs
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
    'COMPLETING': 'cyan', 'COMPLETED': 'green', 'SKIPPED': 'dim',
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


def jobs_table(rows: List[dict], states: Dict[str, str], title: str) -> Table:
    table = Table(title=title, box=box.SIMPLE_HEAVY, title_justify='left')
    table.add_column('job', style='bold')
    table.add_column('slurm id', justify='right')
    table.add_column('after')
    table.add_column('state')
    for row in rows:
        table.add_row(row['name'], str(row.get('jobid') or '—'),
                      deps_text(row.get('depends_on') or {}), styled(states.get(row['name'])))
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


def cmd_run(args) -> int:
    from .jobs import Manifest
    if args.dry_run:
        return cmd_plan(args)

    manifest = Manifest(args.manifest, _submit=False, run_id=args.run_id,
                        lux_root=args.lux_root, cluster=args.cluster)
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
    title = f'catena run · {manifest.run_id}'
    data = f"{manifest.lux_root.rstrip('/')}/{manifest.run_id}"
    text = f'run [bold]{manifest.run_id}[/bold] · data in [cyan]{data}[/cyan]'
    if manifest.remote:
        text += (f' on {manifest.cluster_profile}\nlogs in [cyan]{manifest.log_dir}[/cyan] '
                 f'[dim]({manifest.run_id}.<job>.<id>.out)[/dim]')
    console.print(Panel.fit(text, border_style='green'))
    if not args.wait:
        console.print(jobs_table(record['jobs'], {}, title))
        console.print(f'[dim]follow with:[/dim] catena status {manifest.run_id} --watch')
        return 0

    jobs = manifest.jobs

    def poll(states):
        jobs.poll(states)
        return states, jobs.done(states)

    return summarize(watch(record['jobs'], poll, title, args.poll))


def load_record(run: str) -> dict:
    from .jobs.factory import RUNS_DIR
    path = Path(run)
    if not path.is_file():
        path = RUNS_DIR / f'{run}.json'
    if not path.is_file():
        raise FileNotFoundError(f'no recorded run {run!r} (looked in {RUNS_DIR})')
    return json.loads(path.read_text())


def cmd_status(args) -> int:
    from .jobs.slurm import SlurmJob
    from .lib.slurmrest import SlurmREST
    try:
        record = load_record(args.run)
    except FileNotFoundError as e:
        console.print(f'[bold red]✖ {e}[/bold red]')
        return 1

    client = SlurmREST(record['profile'])
    rows = [r for r in record['jobs'] if r.get('jobid')]
    title = f"catena status · {record['run_id']}"

    def poll(states):
        for r in rows:
            if states.get(r['name']) not in SlurmJob.FINAL_STATES:
                states[r['name']] = client.job_state(r['jobid'])
        return states, all(states.get(r['name']) in SlurmJob.FINAL_STATES for r in rows)

    if args.watch:
        return summarize(watch(rows, poll, title, args.poll))
    states, _ = poll({})
    console.print(jobs_table(rows, states, title))
    return 0


def cmd_runs(args) -> int:
    from .jobs.factory import RUNS_DIR
    files = sorted(RUNS_DIR.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    table = Table(title='recent catena runs', box=box.SIMPLE_HEAVY, title_justify='left')
    table.add_column('run id', style='bold')
    table.add_column('submitted')
    table.add_column('jobs', justify='right')
    table.add_column('manifest')
    for f in files[:args.limit]:
        r = json.loads(f.read_text())
        table.add_row(r['run_id'], r.get('submitted', ''), str(len(r.get('jobs', []))),
                      r.get('manifest', ''))
    console.print(table if files else '[dim]no runs recorded yet[/dim]')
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
    p.set_defaults(func=cmd_run)

    p = sub.add_parser('status', parents=[common], help='show the state of a recorded run')
    p.add_argument('run', help='run id or path to a run record')
    p.add_argument('--watch', action='store_true')
    p.add_argument('--poll', type=int, default=10)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('runs', parents=[common], help='list recent runs')
    p.add_argument('--limit', type=int, default=20)
    p.set_defaults(func=cmd_runs)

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
