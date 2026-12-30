# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""`catena-bench env`: open a results folder and record the cluster.

    RUN=$(catena-bench env --exp E2 --tier nightly)

makes `results/E2/<date>_<commit>_nightly/` and writes `manifest.json` in it (booklet
Appendix B): the cluster, its Slurm version and API versions served, the settings that
change results, each tool's version, this machine, and the seed. It prints the folder,
so a lab procedure can keep it in $RUN.

A field that can't be found is written as null, never left out, so `jq` and the results
paper see the same shape every time, and an empty field is a visible question.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from . import slurm
from .spec import BENCH, Experiment, expand, load_tools

MANIFEST = 'manifest.json'


def git_commit(repo: Path = BENCH.parent) -> str:
    """The catena commit under test (short), with '-dirty' if catena's source has local
    edits. $CATENA_COMMIT wins, for a checkout without .git (a CI artifact, a wheel)."""
    if os.environ.get('CATENA_COMMIT'):
        return os.environ['CATENA_COMMIT']
    # safe.directory: the repository is often mounted from another user (dev/slurm's
    # /data), and git refuses to read it without this
    git = ['git', '-c', 'safe.directory=*', '-C', str(repo)]
    try:
        sha = subprocess.run(git + ['rev-parse', '--short', 'HEAD'],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(git + ['status', '--porcelain', '--', 'src'],
                               capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        sha = ''
    if not sha:
        sha = _read_head(repo)
        if not sha:
            return 'unknown'
        return sha                       # without git, local edits can't be seen
    return sha + ('-dirty' if dirty.strip() else '')


def _read_head(repo: Path) -> str:
    """The commit from .git itself, for machines without git (the dev/slurm image)."""
    gitdir = repo / '.git'
    try:
        head = (gitdir / 'HEAD').read_text().strip()
        if not head.startswith('ref: '):
            return head[:7]
        ref = head[5:]
        if (gitdir / ref).exists():
            return (gitdir / ref).read_text().strip()[:7]
        for line in (gitdir / 'packed-refs').read_text().splitlines():
            if line.endswith(' ' + ref):
                return line.split()[0][:7]
    except OSError:
        pass
    return ''


def results_root(lab: Dict) -> Path:
    return Path(os.environ.get('CATENA_BENCH_RESULTS') or lab.get('results')
                or BENCH / 'results')


def new_run_dir(exp_id: str, tier: str, lab: Dict, commit: Optional[str] = None) -> Path:
    """results/<exp>/<date>_<commit>_<tier>, with -2, -3 … if that exists already."""
    commit = commit or git_commit()
    base = results_root(lab) / exp_id / f"{datetime.now():%Y-%m-%d}_{commit}_{tier}"
    path, n = base, 2
    while path.exists():
        path = base.with_name(f'{base.name}-{n}')
        n += 1
    path.mkdir(parents=True)
    return path


def tool_version(tool: dict, values: Dict) -> Optional[str]:
    """The first line a tool's `version` command prints, or None."""
    cmd = tool.get('version')
    if not cmd:
        return None
    try:
        p = subprocess.run(expand(cmd, values, strict=False), shell=True, capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (p.stdout or p.stderr).strip().splitlines()
    return text[0].strip() if p.returncode == 0 and text else None


def machine() -> dict:
    mem_gb = None
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                if line.startswith('MemTotal:'):
                    mem_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    return {'role': os.environ.get('CATENA_BENCH_ROLE', 'harness'), 'host': platform.node(),
            'cpus': os.cpu_count(), 'memory_gb': mem_gb, 'kernel': platform.release(),
            'os': platform.platform(), 'python': platform.python_version()}


def api_versions(lab: Dict) -> list:
    """The REST API versions slurmrestd serves, through catena's own reader of the
    OpenAPI document, when `catena check` can reach the cluster profile."""
    cluster = lab.get('cluster')
    if not cluster:
        return []
    try:
        p = subprocess.run(['catena', 'check', '--cluster', str(cluster)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = re.findall(r'v?(0\.0\.\d+)', p.stdout + p.stderr)
    return sorted(set(found))


def build_manifest(exp: Experiment, tier: str, lab: Dict, commit: str,
                   tools: Optional[Dict[str, dict]] = None) -> dict:
    cfg = slurm.config()
    if tools is None:
        tools = load_tools(exp.path.parent) if exp.path else load_tools()
    versions = {}
    for name in sorted({t for s in exp.steps for t in s.tools}):
        if name in tools:
            versions[name] = tool_version(tools[name], lab)
    served = api_versions(lab)
    return {
        'experiment': exp.id,
        'title': exp.title,
        'tier': tier,
        'catena_commit': commit,
        'started': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'seed': exp.seed,
        'cluster': {
            'profile': lab.get('cluster'),
            'slurm': slurm.version(),
            'api_versions': served,
            'api_used': served[-1] if served else None,
            'nodes': len(slurm.nodes()) or None,
            'node_list': slurm.nodes(),
            'simulated': bool(lab.get('simulated', False)),
            'accounting': (cfg.get('AccountingStorageType', 'accounting_storage/none')
                           != 'accounting_storage/none') if cfg else None,
            'settings': {k: cfg.get(k) for k in slurm.SETTINGS} if cfg else {},
        },
        'baselines': versions,
        'machines': [machine()],
        'repetitions': None,                 # filled in by `run`, per step
        'order': 'ABAB',
        'queue': 'empty',
        'harness': {'command': ' '.join(shlex.quote(a) for a in sys.argv)},
    }


def open_run(exp: Experiment, tier: str, lab: Dict,
             tools: Optional[Dict[str, dict]] = None) -> Path:
    commit = git_commit()
    path = new_run_dir(exp.id, tier, lab, commit)
    manifest = build_manifest(exp, tier, lab, commit, tools)
    (path / MANIFEST).write_text(json.dumps(manifest, indent=2) + '\n')
    return path


def read_manifest(run: Path) -> dict:
    try:
        return json.loads((Path(run) / MANIFEST).read_text())
    except FileNotFoundError:
        raise SystemExit(f'{run} has no {MANIFEST}: open it with `catena-bench env` first') \
            from None
