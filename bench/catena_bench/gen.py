# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Seeded test pipelines: the same DAG written for every tool the plan compares.

    catena-bench gen dag --seed 2 --shape chain:50,fan:1x200,layers:10x20,wide:1000 \
        --job true --formats catena,sbatch,snakemake,nextflow --out /lab/e2

writes one folder per shape (`chain-50/`, `fan-1x200/`, …), each with:

    dag.json      the graph itself: jobs, parents, seed, shape (the harness reads this)
    job.sh        what every job runs (`--job`, default `true`)
    catena.yml    catena's manifest
    submit.sh     a bare `sbatch` loop with --dependency=afterok, in topological order
    Snakefile     one rule per job, a marker file per job carrying the order
    main.nf       one Nextflow process per job, wired by value channels
    nextflow.config

Job names carry the placeholder `CBTOKEN`. The runner copies a shape folder for each
repetition and replaces it with a fresh token, so every run's jobs are told apart in
`sacct` and a run can never be confused with the previous one (the LUX bench does the
same with its workload names).

The shapes, from the test plan:

    chain:N      N jobs, each after the one before
    fan:AxB      A independent roots, each followed by B children (a fan-out)
    layers:LxW   L layers of W jobs; each job after one or two seeded jobs of the layer
                 above (E1's 100-job DAG is layers:10x10)
    wide:N       N independent jobs (the worst case for watching)

The same seed always gives the same graph, byte for byte, on any machine.
"""
from __future__ import annotations

import json
import shutil
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

TOKEN = 'CBTOKEN'          # replaced per repetition by the runner
FORMATS = ('catena', 'sbatch', 'snakemake', 'nextflow')

# Every tool asks for the same, smallest resources, so only the tools differ.
CPUS, MEM_MB, MINUTES = 1, 64, 5


@dataclass
class Dag:
    shape: str
    seed: int
    jobs: List[str] = field(default_factory=list)
    parents: Dict[str, List[str]] = field(default_factory=dict)

    def add(self, name: str, parents: Iterable[str] = ()) -> None:
        self.jobs.append(name)
        self.parents[name] = list(parents)

    @property
    def leaves(self) -> List[str]:
        """Jobs nothing depends on: what the Snakemake `all` rule asks for."""
        used = {p for ps in self.parents.values() for p in ps}
        return [j for j in self.jobs if j not in used]

    def as_dict(self) -> dict:
        return {'shape': self.shape, 'seed': self.seed, 'jobs': len(self.jobs),
                'edges': sum(len(p) for p in self.parents.values()),
                'parents': self.parents, 'order': self.jobs}


def _name(i: int) -> str:
    return f'{TOKEN}_j{i:05d}'


def build(shape: str, seed: int) -> Dag:
    """The graph for one shape. Jobs are listed in a valid submission order."""
    kind, _, arg = shape.partition(':')
    rng = random.Random(f'{seed}:{shape}')        # stable across Python versions
    dag = Dag(shape=shape, seed=seed)
    try:
        if kind == 'chain':
            n = int(arg)
            for i in range(n):
                dag.add(_name(i), [_name(i - 1)] if i else [])
        elif kind == 'wide':
            for i in range(int(arg)):
                dag.add(_name(i))
        elif kind == 'fan':
            roots, children = (int(x) for x in arg.split('x'))
            i = 0
            for _ in range(roots):
                root = _name(i)
                dag.add(root)
                i += 1
                for _ in range(children):
                    dag.add(_name(i), [root])
                    i += 1
        elif kind == 'layers':
            layers, width = (int(x) for x in arg.split('x'))
            above: List[str] = []
            i = 0
            for _ in range(layers):
                this = []
                for _ in range(width):
                    name = _name(i)
                    i += 1
                    k = min(len(above), rng.choice((1, 2)))
                    dag.add(name, sorted(rng.sample(above, k)) if k else [])
                    this.append(name)
                above = this
        else:
            raise ValueError
    except ValueError:
        raise ValueError(f"unknown shape {shape!r}: use chain:N, fan:AxB, layers:LxW or wide:N") \
            from None
    if not dag.jobs:
        raise ValueError(f'shape {shape!r} has no jobs')
    return dag


def folder_name(shape: str) -> str:
    """chain:50 -> chain-50 (a colon is awkward in paths and Slurm options)."""
    return re.sub(r'[^A-Za-z0-9x]+', '-', shape)


# ── one writer per tool ──────────────────────────────────────────────────────────

def write_job(folder: Path, job: str) -> None:
    (folder / 'job.sh').write_text(
        '#!/bin/bash\n'
        '# What every job of this test pipeline runs (catena-bench gen --job).\n'
        f'{job}\n')
    (folder / 'job.sh').chmod(0o755)


def write_catena(folder: Path, dag: Dag) -> None:
    """catena's manifest. The cluster and partition come from `catena run --cluster
    --partition`, so the same file runs on the dev container, the home lab and Azure."""
    lines = [
        '---',
        f'# catena-bench gen dag --seed {dag.seed} --shape {dag.shape}',
        'version: 1.0',
        'cluster_profile: bench      # overridden with catena run --cluster',
        'job_options:',
        f'  - bench: &bench {{cpus_per_task: {CPUS}, tasks: 1, '
        f'memory_per_node: {MEM_MB}, time_limit: {MINUTES}}}',
        'jobs:',
    ]
    for j in dag.jobs:
        lines.append(f'  - {j}:')
        lines.append('      job_script: job.sh')
        if dag.parents[j]:
            lines.append(f"      dependencies: {{afterok: [{', '.join(dag.parents[j])}]}}")
        lines.append('      job: *bench')
    (folder / 'catena.yml').write_text('\n'.join(lines) + '\n')


def write_sbatch(folder: Path, dag: Dag) -> None:
    """The bare baseline: one `sbatch` per job, in order, nothing else. This is what a
    careful person writes by hand, and the floor catena is judged against."""
    ids = {j: f'id{i}' for i, j in enumerate(dag.jobs)}
    lines = [
        '#!/bin/bash',
        f'# catena-bench gen dag --seed {dag.seed} --shape {dag.shape}',
        '# Submits every job with sbatch, parents first, and exits once all are accepted.',
        'set -euo pipefail',
        'cd "$(dirname "$0")"',
        'P=()',
        '[ -n "${CB_PARTITION:-}" ] && P=(--partition="$CB_PARTITION")',
        f'S=(--parsable -o /dev/null -e /dev/null -c {CPUS} --mem={MEM_MB} -t {MINUTES})',
    ]
    for j in dag.jobs:
        dep = ''
        if dag.parents[j]:
            dep = ' --dependency=afterok:' + ':'.join(f'${{{ids[p]}%%;*}}' for p in dag.parents[j])
        lines.append(f'{ids[j]}=$(sbatch "${{S[@]}}" "${{P[@]}}" -J {j}{dep} job.sh)')
    (folder / 'submit.sh').write_text('\n'.join(lines) + '\n')
    (folder / 'submit.sh').chmod(0o755)


def write_snakemake(folder: Path, dag: Dag) -> None:
    """One rule per job; a job's marker file is the input of its children. Run with the
    Slurm executor plugin (tools.toml has the exact command line)."""
    out = [f'# catena-bench gen dag --seed {dag.seed} --shape {dag.shape}', '',
           'rule all:',
           '    input: [' + ', '.join(f'"done/{j}"' for j in dag.leaves) + ']', '']
    for j in dag.jobs:
        out += [f'rule {j}:']
        if dag.parents[j]:
            out.append('    input: [' + ', '.join(f'"done/{p}"' for p in dag.parents[j]) + ']')
        out += [f'    output: "done/{j}"',
                f'    resources: mem_mb={MEM_MB}, runtime={MINUTES}, cpus_per_task={CPUS}',
                '    shell: "bash job.sh && touch {output}"', '']
    (folder / 'Snakefile').write_text('\n'.join(out))


def write_nextflow(folder: Path, dag: Dag) -> None:
    """One process per job. A process's `val` output feeds its children, which is how
    Nextflow expresses "after"; nothing is staged, so only the scheduling is compared."""
    out = [f'// catena-bench gen dag --seed {dag.seed} --shape {dag.shape}',
           'nextflow.enable.dsl = 2', '']
    for j in dag.jobs:
        out.append(f'process {j} {{')
        if dag.parents[j]:
            out.append('    input:')
            out += [f'    val p{k}' for k in range(len(dag.parents[j]))]
        out += ['    output:', '    val true', '    script:',
                '    """', '    bash ${projectDir}/job.sh', '    """', '}', '']
    out.append('workflow {')
    for j in dag.jobs:
        args = ', '.join(f'{p}.out' for p in dag.parents[j])
        out.append(f'    {j}({args})')
    out.append('}')
    (folder / 'main.nf').write_text('\n'.join(out) + '\n')
    (folder / 'nextflow.config').write_text(
        '// The same resources as every other tool; the queue comes from -process.queue\n'
        "process.executor = 'slurm'\n"
        f'process.cpus = {CPUS}\n'
        f"process.memory = '{MEM_MB} MB'\n"
        f"process.time = '{MINUTES}m'\n"
        # submit as fast as Nextflow allows: its defaults throttle to protect clusters,
        # which would measure the throttle, not the tool
        "executor.queueSize = 100000\n"
        "executor.submitRateLimit = '1000/1s'\n")


WRITERS = {'catena': write_catena, 'sbatch': write_sbatch,
           'snakemake': write_snakemake, 'nextflow': write_nextflow}


def gen_dags(shapes: Iterable[str], seed: int, out: Path, job: str = 'true',
             formats: Iterable[str] = FORMATS) -> List[Path]:
    """Write every shape in every format. Returns the shape folders."""
    formats = list(formats)
    unknown = sorted(set(formats) - set(WRITERS))
    if unknown:
        raise ValueError(f"unknown format(s) {', '.join(unknown)}: use {', '.join(FORMATS)}")
    folders = []
    for shape in shapes:
        shape = shape.strip()
        if not shape:
            continue
        dag = build(shape, seed)
        folder = Path(out) / folder_name(shape)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'dag.json').write_text(json.dumps(
            {**dag.as_dict(), 'job': job, 'formats': formats}, indent=1) + '\n')
        write_job(folder, job)
        for f in formats:
            WRITERS[f](folder, dag)
        folders.append(folder)
    return folders


# ── arrays and sweeps (E5) ──────────────────────────────────────────────────────

WORKDIR = 'CBWORKDIR'      # replaced by the run's own folder (Slurm runs a copy of the
                           # batch script from its spool, so a job can't find its files
                           # next to itself)


def _percent(text: str) -> float:
    text = str(text).strip()
    return float(text[:-1]) / 100 if text.endswith('%') else float(text)


def _span(text: str) -> tuple:
    lo, _, hi = str(text).partition('-')
    return float(lo), float(hi or lo)


def gen_arrays(sizes: Iterable[int], seed: int, out: Path, kinds: Iterable[str] = ('count',),
               fail: str = '1%', sleep: str = '1-30', parallel: Optional[int] = None,
               formats: Iterable[str] = FORMATS) -> List[Path]:
    """Job arrays for E5: `count-N` (array: N) and `sweep-N` (a one-parameter sweep of N
    values), every task sleeping a seeded time and a seeded share of them failing.

    Each folder: dag.json (jobs = tasks), tasks.tsv (index, seconds, 1 if it fails),
    job.sh (runs one task, by $SLURM_ARRAY_TASK_ID or its first argument), catena.yml,
    submit.sh (one `sbatch --array`), Snakefile (one job per task, Snakemake's way) and
    main.nf (a process over the indices, with Nextflow's `array` directive)."""
    formats = list(formats)
    lo, hi = _span(sleep)
    share = _percent(fail)
    folders = []
    for kind in kinds:
        if kind not in ('count', 'sweep'):
            raise ValueError(f'unknown array kind {kind!r}: use count or sweep')
        for n in sizes:
            n = int(n)
            rng = random.Random(f'{seed}:{kind}:{n}')
            secs = [round(rng.uniform(lo, hi), 1) for _ in range(n)]
            failing = set(rng.sample(range(n), round(n * share)))
            folder = Path(out) / f'{kind}-{n}'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'tasks.tsv').write_text(''.join(
                f'{i}\t{secs[i]}\t{int(i in failing)}\n' for i in range(n)))
            (folder / 'dag.json').write_text(json.dumps({
                'shape': f'array:{kind}:{n}', 'seed': seed, 'jobs': n, 'tasks': n,
                'failing': sorted(failing), 'parallel': parallel, 'formats': formats,
                'order': [f'{TOKEN}_arr']}, indent=1) + '\n')
            (folder / 'job.sh').write_text(
                '#!/bin/bash\n'
                '# One task of the E5 array: sleep its seeded time, fail if it is meant to.\n'
                'i="${SLURM_ARRAY_TASK_ID:-$1}"\n'
                f'read -r _ secs fails < <(awk -v i="$i" \'$1 == i\' {WORKDIR}/tasks.tsv)\n'
                'sleep "$secs"\n'
                '[ "$fails" = 1 ] && { echo "task $i fails on purpose" >&2; exit 1; }\n'
                'exit 0\n')
            (folder / 'job.sh').chmod(0o755)
            limit = f'\n      array_parallel: {parallel}' if parallel else ''
            if 'catena' in formats:
                array = (f'{n}' if kind == 'count'
                         else '{x: [' + ', '.join(str(i) for i in range(n)) + ']}')
                (folder / 'catena.yml').write_text(
                    f'---\n# catena-bench gen array --seed {seed} --tasks {n} --kinds {kind}\n'
                    'version: 1.0\ncluster_profile: bench\njobs:\n'
                    f'  - {TOKEN}_arr:\n      job_script: job.sh\n      array: {array}{limit}\n'
                    f'      cpus_per_task: {CPUS}\n      tasks: 1\n'
                    f'      memory_per_node: {MEM_MB}\n      time_limit: {MINUTES}\n')
            if 'sbatch' in formats:
                throttle = f'%{parallel}' if parallel else ''
                (folder / 'submit.sh').write_text(
                    '#!/bin/bash\n# One sbatch --array for every task.\nset -euo pipefail\n'
                    'P=()\n[ -n "${CB_PARTITION:-}" ] && P=(--partition="$CB_PARTITION")\n'
                    f'sbatch --parsable -o /dev/null -e /dev/null -c {CPUS} --mem={MEM_MB} '
                    f'-t {MINUTES} "${{P[@]}}" -J {TOKEN}_arr --array=0-{n - 1}{throttle} '
                    f'{WORKDIR}/job.sh\n')
                (folder / 'submit.sh').chmod(0o755)
            if 'snakemake' in formats:
                (folder / 'Snakefile').write_text(
                    f'# catena-bench gen array --seed {seed} --tasks {n} --kinds {kind}\n'
                    f'rule all:\n    input: expand("done/{{i}}", i=range({n}))\n\n'
                    'rule task:\n    output: "done/{i}"\n'
                    f'    resources: mem_mb={MEM_MB}, runtime={MINUTES}, cpus_per_task={CPUS}\n'
                    '    shell: "bash job.sh {wildcards.i} && touch {output}"\n')
            if 'nextflow' in formats:
                (folder / 'main.nf').write_text(
                    f'// catena-bench gen array --seed {seed} --tasks {n} --kinds {kind}\n'
                    'nextflow.enable.dsl = 2\n\n'
                    f'process {TOKEN}_arr {{\n    array {min(n, 1000)}\n'
                    '    errorStrategy \'ignore\'\n    input:\n    val i\n    script:\n'
                    f'    """\n    bash {WORKDIR}/job.sh ${{i}}\n    """\n}}\n\n'
                    f'workflow {{\n    {TOKEN}_arr(Channel.of(0..{n - 1}))\n}}\n')
                (folder / 'nextflow.config').write_text(
                    "process.executor = 'slurm'\n"
                    f"process.cpus = {CPUS}\nprocess.memory = '{MEM_MB} MB'\n"
                    f"process.time = '{MINUTES}m'\nexecutor.queueSize = 100000\n")
            folders.append(folder)
    return folders


def stamp(src: Path, dst: Path, token: str) -> Path:
    """Copy a generated folder for one repetition, with its own job-name token and its
    own path in place of CBWORKDIR."""
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            try:
                text = f.read_text()
            except UnicodeDecodeError:           # data (E3's matrix.parquet): as it is
                shutil.copyfile(f, dst / f.name)
                continue
            (dst / f.name).write_text(text.replace(TOKEN, token).replace(WORKDIR, str(dst)))
            (dst / f.name).chmod(f.stat().st_mode)
    return dst
