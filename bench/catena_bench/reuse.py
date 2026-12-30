# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""E4: retries, reusing earlier outputs, and code snapshots (booklet section 7, C-153).

Two kinds of step live here.

**retry** (`measure = "retry"`) runs one DAG several times in a row, the way a user does
after a failure, and checks that each run does exactly the work it should:

1. *first*: the whole DAG, with one job set to fail on its first attempt. Its
   descendants can't run; everything else completes.
2. *retry*: `catena retry` (or the tool's own way to finish a broken run). Only the
   failed job and what comes after it should run again.
3. *only* and 4. *downstream* (tools that have them): one job from the retry's outputs
   (`--only J --from-run`), then that job and everything after it (`--downstream`).

Every job of the generated pipeline writes one output whose bytes follow from its name
and its parents' outputs, so the harness knows what every output must hold without
running anything. Each job also leaves a mark in `ran/` each time it starts, named with
the phase it ran in, so the harness sees exactly which jobs each phase ran, whatever the
tool. After each phase it hashes every output there is. A repetition counts:

    unneeded_reruns   jobs a phase ran that it didn't need to (had a good output, or
                      weren't asked for): must be zero
    missed_reruns     jobs a phase needed to run and didn't
    changed_outputs   outputs that existed before a phase and were changed or removed
                      by it (a reused output must stay byte for byte the same)
    wrong_outputs     outputs that are missing or don't hold what they must, at the end
    gc_removed_in_use, gc_kept_unused   (catena) `catena gc` removing a snapshot a run
                      uses, or keeping one no run uses

The booklet asks for BLAKE3; the harness uses SHA-256 from the standard library, which
answers the same question (did a byte change?) with nothing to install.

**snapshot** (`measure = "snapshot"`) times catena's code snapshot of four generated
repository shapes against `git archive` of the same files, records each snapshot's hash
(`hashes.json`, so two machines can be compared with `catena-bench hashes A B`), and
checks that the shape over the size limit is refused with the big file named.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

from . import gen

#: what the phases of a retry step are called, in the order they run, and the key of
#: each one's command in tools.toml
PHASES = ('first', 'retry', 'only', 'downstream')
#: run-id suffix of each phase's catena run (the first run's id is the token itself)
SUFFIX = {'first': '', 'retry': '-r', 'only': '-o', 'downstream': '-d'}
REPO_SHAPES = ('small', 'project-40m', 'stray-data', 'ignored')


# ── the generated pipeline ──────────────────────────────────────────────────────────

JOB_SCRIPT = r'''#!/bin/bash
# One job of catena-bench's E4 pipeline. Writes one output made from this job's name
# and its parents' outputs, so the harness knows what every output must hold.
#
#   catena:    the job is $LUX_TASK; inputs come as $LUX_IN_P0, $LUX_IN_P1, ...
#   snakemake: job-e4.sh NAME OUTPUT INPUT...
set -u
W=CBWORKDIR
if [ -n "${LUX_TASK:-}" ]; then
  name="$LUX_TASK"; out="$LUX_OUT_DATA/out.txt"; ins=()
  for v in $(compgen -A variable LUX_IN_P | sort); do ins+=("${!v}/out.txt"); done
else
  name="$1"; out="$2"; shift 2; ins=("$@")
fi
# a mark for each start, named with the phase the harness is in
mkdir -p "$W/ran"
touch "$W/ran/$(cat "$W/phase")~$name~$$-$RANDOM"
# the job the harness chose fails once: on its first attempt only
if [ -e "$W/fail-$name" ] && [ ! -e "$W/failed-$name" ]; then
  touch "$W/failed-$name"
  echo "$name fails on its first attempt, on purpose (catena-bench E4)" >&2
  exit 1
fi
mkdir -p "$(dirname "$out")"
{ echo "$name"; cat "${ins[@]}" /dev/null; } | sha256sum > "$out"
'''


def write_pipeline(folder: Path, dag: gen.Dag) -> None:
    """E4's version of a generated DAG, for catena (with Lux outputs) and Snakemake."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'job-e4.sh').write_text(JOB_SCRIPT)
    (folder / 'job-e4.sh').chmod(0o755)
    lines = [
        '---',
        f'# catena-bench gen reuse --seed {dag.seed} --shape {dag.shape}',
        'version: 1.0',
        'cluster_profile: bench      # overridden with catena run --cluster',
        'job_options:',
        f'  - bench: &bench {{cpus_per_task: {gen.CPUS}, tasks: 1, '
        f'memory_per_node: {gen.MEM_MB}, time_limit: {gen.MINUTES}}}',
        'jobs:',
    ]
    for j in dag.jobs:
        lines += [f'  - {j}:', '      job_script: job-e4.sh',
                  '      outputs: {data: {kind: blob}}']
        if dag.parents[j]:
            # p0, p1 ... in the parents' order: the job reads them in that order
            ins = ', '.join(f'p{k}: {p}.data' for k, p in enumerate(dag.parents[j]))
            lines.append(f'      inputs: {{{ins}}}')
        lines.append('      job: *bench')
    (folder / 'catena.yml').write_text('\n'.join(lines) + '\n')

    smk = [f'# catena-bench gen reuse --seed {dag.seed} --shape {dag.shape}', '',
           'rule all:',
           '    input: [' + ', '.join(f'"out/{j}.txt"' for j in dag.leaves) + ']', '']
    for j in dag.jobs:
        smk.append(f'rule {j}:')
        if dag.parents[j]:
            smk.append('    input: [' + ', '.join(f'"out/{p}.txt"' for p in dag.parents[j]) + ']')
        smk += [f'    output: "out/{j}.txt"',
                f'    resources: mem_mb={gen.MEM_MB}, runtime={gen.MINUTES}, '
                f'cpus_per_task={gen.CPUS}',
                f'    shell: "bash job-e4.sh {j} {{output}} {{input}}"', '']
    (folder / 'Snakefile').write_text('\n'.join(smk))
    (folder / 'dag.json').write_text(json.dumps(dag.as_dict(), indent=1) + '\n')
    # what the harness and the tools write next to the pipeline stays out of catena's
    # code snapshot, so every phase runs the same snapshot
    (folder / '.gitignore').write_text('ran/\nphase\nfail-*\nfailed-*\nlux/\nout/\n'
                                       '.snakemake/\nfaulty.yml\n')


def gen_pipelines(shapes: Iterable[str], seed: int, out: Path) -> List[Path]:
    """`catena-bench gen reuse`: one folder per shape under `out`."""
    made = []
    for shape in shapes:
        folder = Path(out) / gen.folder_name(shape)
        write_pipeline(folder, gen.build(shape, seed))
        made.append(folder)
    return made


def expected(parents: Dict[str, List[str]], order: List[str]) -> Dict[str, bytes]:
    """What each job's output must hold: `sha256sum` of its name and its parents'
    outputs, as the job script writes it."""
    want: Dict[str, bytes] = {}
    for j in order:
        h = hashlib.sha256((j + '\n').encode())
        for p in parents[j]:
            h.update(want[p])
        want[j] = f'{h.hexdigest()}  -\n'.encode()
    return want


def descendants(parents: Dict[str, List[str]], job: str) -> Set[str]:
    children: Dict[str, List[str]] = {}
    for j, ps in parents.items():
        for p in ps:
            children.setdefault(p, []).append(j)
    seen, todo = set(), [job]
    while todo:
        for c in children.get(todo.pop(), []):
            if c not in seen:
                seen.add(c)
                todo.append(c)
    return seen


def pick(parents: Dict[str, List[str]], order: List[str], rng: random.Random) -> str:
    """A job in the middle of the DAG: with a parent and a child, so a retry has
    something to reuse and something to re-run after it (any job if none is)."""
    middle = [j for j in order if parents[j] and descendants(parents, j)]
    return rng.choice(middle or order)


# ── where each tool keeps its outputs ───────────────────────────────────────────────

def output_paths(kind: str, work: Path, token: str, runs: List[str],
                 jobs: Iterable[str]) -> Dict[str, Path]:
    """Each job's output as it stands after the phases in `runs` (newest last):
    a job's newest output wins, which is the one the next run would read."""
    found: Dict[str, Path] = {}
    for j in jobs:
        if kind == 'lux':
            for phase in reversed(runs):
                p = work / 'lux' / f'{token}{SUFFIX[phase]}' / j / 'data' / 'out.txt'
                # only a sealed output is one: a job that wrote its file and then failed
                # to seal it (exit 3) left nothing the next run may reuse
                if p.is_file() and (p.parent / '_lux.json').is_file():
                    found[j] = p
                    break
        else:
            p = work / 'out' / f'{j}.txt'
            if p.is_file():
                found[j] = p
    return found


def hash_all(work: Path) -> Dict[str, str]:
    """SHA-256 of every output file under the run's folder, by path."""
    roots = [work / 'lux', work / 'out']
    hashes = {}
    for root in roots:
        if root.is_dir():
            for f in sorted(root.rglob('out.txt' if root.name == 'lux' else '*.txt')):
                if '_code' not in f.parts:
                    hashes[str(f.relative_to(work))] = hashlib.sha256(f.read_bytes()).hexdigest()
    return hashes


def started(work: Path, phase: str) -> List[str]:
    """Jobs that started in `phase`, once per start (a job started twice is listed
    twice)."""
    ran = work / 'ran'
    if not ran.is_dir():
        return []
    return sorted(f.name.split('~')[1] for f in ran.iterdir() if f.name.startswith(phase + '~'))


# ── one repetition of a retry step ──────────────────────────────────────────────────

def run_retry(spec: dict, values: Dict[str, Any], expand: Callable[[str, dict], str],
              log: Path, env: Dict[str, str], rng: random.Random,
              timeout: float) -> Dict[str, Any]:
    """Run the phases the tool has, and count what each one ran and changed."""
    work, token = Path(values['work']), str(values['token'])
    info = json.loads((work / 'dag.json').read_text())
    parents, order = info['parents'], info['order']
    want = expected(parents, order)
    kind = spec.get('outputs', 'files')
    env = {**env, 'LUX_ROOT': str(work / 'lux')}

    failing = pick(parents, order, rng)
    only = pick(parents, order, rng)
    (work / f'fail-{failing}').write_text('')
    values = {**values, 'fail': failing, 'only': only}
    m: Dict[str, Any] = {'unneeded_reruns': 0, 'missed_reruns': 0, 'changed_outputs': 0}
    notes: List[str] = []
    done: List[str] = []
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, 'w') as out:
        for phase in PHASES:
            cmd = spec.get(phase)
            if not cmd:
                continue
            if phase == 'retry' and not done:
                break
            before = hash_all(work)
            good = {j for j, p in output_paths(kind, work, token, done, order).items()
                    if p.read_bytes() == want[j]}
            # what this phase must run, and nothing else
            if phase == 'first':
                needed = set(order) - descendants(parents, failing) - {failing}
                allowed = set(order)
            elif phase == 'retry':
                needed = set(order) - good
                allowed = needed
            elif phase == 'only':
                needed = allowed = {only}
            else:
                needed = allowed = {only} | descendants(parents, only)
            (work / 'phase').write_text(phase)
            command = expand(cmd, values)
            out.write(f'$ {command}\n')
            out.flush()
            t0 = time.monotonic()
            try:
                p = subprocess.run(command, shell=True, executable='/bin/bash', cwd=work,
                                   env=env, stdout=out, stderr=subprocess.STDOUT,
                                   timeout=timeout)
                code = p.returncode
            except subprocess.TimeoutExpired:
                code = None
                notes.append(f'{phase} timed out after {timeout:.0f} s')
            m[f'{phase}_s'] = round(time.monotonic() - t0, 3)
            m[f'{phase}_exit'] = code
            done.append(phase)
            ran = started(work, phase)
            ran_set = set(ran)
            twice = len(ran) - len(ran_set)
            m[f'{phase}_ran'] = len(ran)
            if phase != 'first':
                m['unneeded_reruns'] += len(ran_set - allowed) + twice
                m['missed_reruns'] += len(needed - ran_set)
                if ran_set - allowed:
                    notes.append(f"{phase} ran {', '.join(sorted(ran_set - allowed)[:5])} "
                                 f"needlessly")
            elif failing not in ran_set:
                notes.append(f'the first run never started {failing}, the job set to fail')
            after = hash_all(work)
            changed = [k for k, h in before.items() if after.get(k) != h]
            m['changed_outputs'] += len(changed)
            if changed:
                notes.append(f"{phase} changed {', '.join(changed[:3])}")
            if code is None:
                break
        # every output, as the last phase left it, must hold what it should
        final = output_paths(kind, work, token, [ph for ph in done if ph in ('first', 'retry')],
                             order)
        wrong = [j for j in order if j not in final or final[j].read_bytes() != want[j]]
        for phase in ('only', 'downstream'):
            if phase in done:
                for j in ({only} if phase == 'only' else {only} | descendants(parents, only)):
                    p = output_paths(kind, work, token, [phase], [j]).get(j)
                    if p is None or p.read_bytes() != want[j]:
                        wrong.append(f'{j} ({phase})')
        m['wrong_outputs'] = len(wrong)
        if wrong:
            notes.append(f"wrong or missing outputs: {', '.join(wrong[:5])}")
        if spec.get('gc') and 'retry' in done:
            m.update(check_gc(spec, values, expand, work, env, out, notes))
    m['jobs'] = len(order)
    if notes:
        m['note'] = '; '.join(notes)
    m['failing_job'], m['only_job'] = failing, only
    return m


def check_gc(spec, values, expand, work: Path, env, out, notes) -> Dict[str, int]:
    """`catena gc` must remove a snapshot no run uses and keep the runs' own. A stray
    snapshot is planted and both are made to look old (gc leaves the last hour's)."""
    code = work / 'lux' / '_code'
    if not code.is_dir():
        notes.append('the runs stored no code snapshot')
        return {'gc_removed_in_use': 1}
    in_use = [d for d in code.iterdir() if d.is_dir() and not d.name.startswith('.')]
    stray = code / ('0' * 16)
    stray.mkdir(exist_ok=True)
    (stray / 'old.py').write_text('print("no run uses this")\n')
    old = time.time() - 2 * 3600
    for d in in_use + [stray]:
        os.utime(d, (old, old))
    command = expand(spec['gc'], values)
    out.write(f'$ {command}\n')
    out.flush()
    subprocess.run(command, shell=True, executable='/bin/bash', cwd=work, env=env,
                   stdout=out, stderr=subprocess.STDOUT, timeout=120)
    removed = [d.name for d in in_use if not d.exists()]
    if removed:
        notes.append(f"catena gc removed snapshot(s) in use: {', '.join(removed)}")
    if stray.exists():
        notes.append('catena gc kept a snapshot no run uses')
    return {'gc_removed_in_use': len(removed), 'gc_kept_unused': int(stray.exists())}


# ── repository shapes for snapshots ─────────────────────────────────────────────────

WORDS = ('def class return import self value data result model run task job path file '
         'list dict for in if else while with open read write print config load save '
         'step input output batch train test score rate mean sum count index name').split()


def _text(rng: random.Random, size: int) -> bytes:
    """Code-like text: compresses about as well as source does."""
    out, n = [], 0
    while n < size:
        line = '    ' * rng.randint(0, 3) + ' '.join(rng.choices(WORDS, k=rng.randint(3, 10)))
        out.append(line)
        n += len(line) + 1
    return ('\n'.join(out) + '\n').encode()[:size]


def gen_repos(out: Path, seed: int, shapes: Iterable[str] = REPO_SHAPES) -> Dict[str, Path]:
    """The four repository shapes of E4, the same bytes on every machine for a seed:

        small         a script folder: 12 files, about 60 KB
        project-40m   5,000 files, 40 MB: 4,000 source files (8 MB) and 1,000 binary
                      assets (32 MB)
        stray-data    project-40m plus a 30 MB data file left in by mistake, which puts
                      it over the 50 MB snapshot limit
        ignored       project-40m with a .gitignore that leaves the assets out

    Each is also committed to git (with a fixed author and date) where git is
    installed, so `git archive` has the same files to work on.
    """
    made = {}
    for shape in shapes:
        folder = Path(out) / shape
        if (folder / '.complete').exists():
            made[shape] = folder
            continue
        shutil.rmtree(folder, ignore_errors=True)
        rng = random.Random(f'{seed}:{"project" if shape != "small" else "small"}')
        if shape == 'small':
            for i in range(12):
                _write(folder / ('README.md' if i == 0 else f'step{i:02d}.py'), _text(rng, 5000))
        else:
            for i in range(4000):
                _write(folder / 'src' / f'pkg{i // 100:02d}' / f'mod{i:04d}.py', _text(rng, 2048))
            for i in range(1000):
                _write(folder / 'assets' / f'a{i // 100:02d}' / f'img{i:04d}.bin',
                       rng.randbytes(32 * 1024))
            if shape == 'stray-data':
                _write(folder / 'data' / 'big.csv', rng.randbytes(30 * 1024 * 1024))
            if shape == 'ignored':
                _write(folder / '.gitignore', b'assets/\n')
        _git_commit(folder)
        (folder / '.complete').write_text('')
        made[shape] = folder
    return made


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _git_commit(folder: Path) -> None:
    if not shutil.which('git'):
        return
    env = {**os.environ, 'GIT_AUTHOR_NAME': 'catena-bench', 'GIT_AUTHOR_EMAIL': 'bench@localhost',
           'GIT_COMMITTER_NAME': 'catena-bench', 'GIT_COMMITTER_EMAIL': 'bench@localhost',
           'GIT_AUTHOR_DATE': '2027-01-01T00:00:00Z', 'GIT_COMMITTER_DATE': '2027-01-01T00:00:00Z'}
    for cmd in (['git', 'init', '-q'], ['git', 'add', '-A'],
                ['git', 'commit', '-q', '-m', 'catena-bench E4 repository']):
        subprocess.run(cmd, cwd=folder, env=env, check=True, stdout=subprocess.DEVNULL)


# ── one repetition of a snapshot step ───────────────────────────────────────────────

def snapshot_once(tool: str, spec: dict, values: Dict[str, Any],
                  expand: Callable[[str, dict], str], log: Path,
                  env: Dict[str, str]) -> Dict[str, Any]:
    """Time one snapshot of one repository shape.

    catena's time is the snapshot alone, measured inside a fresh Python process (the
    `snap` helper below), so it isn't Python's start-up; git archive's is the command's
    own run time, which is nearly all git's work. Both write the same compressed tar.
    """
    command = expand(spec['snapshot'], values)
    log.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    p = subprocess.run(command, shell=True, executable='/bin/bash', env=env,
                       capture_output=True, text=True, timeout=600)
    wall = time.monotonic() - t0
    log.write_text(f'$ {command}\n{p.stdout}{p.stderr}')
    m: Dict[str, Any] = {}
    shape = str(values.get('repo', ''))
    result = _last_json(p.stdout)
    if spec.get('catena'):
        if result is None:
            m['note'] = f'no result from the snapshot (exit {p.returncode}): {p.stderr[-300:]}'
            return m
        if result.get('refused'):
            m['refused'] = 1
            m['refusal'] = result['refused']
        else:
            m.update(snapshot_s=result['seconds'], files=result['files'],
                     mb=round(result['bytes'] / 1024 / 1024, 2),
                     archive_mb=round(result['archive'] / 1024 / 1024, 2),
                     hash=result['hash'])
        if shape == 'stray-data':
            # refused, naming the file that put it over the limit
            ok = bool(result.get('refused')) and 'big.csv' in result.get('refused', '')
            m['unrefused'] = 0 if ok else 1
    elif p.returncode == 0:
        m['snapshot_s'] = round(wall, 4)
        try:
            m['archive_mb'] = round(int(p.stdout.split()[-1]) / 1024 / 1024, 2)
        except (IndexError, ValueError):
            pass
    else:
        m['note'] = f'exit {p.returncode}: {p.stderr[-300:]}'
    return m


def _last_json(text: str) -> Optional[dict]:
    for line in reversed(text.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


def write_hashes(run: Path, shape: str, digest: str) -> None:
    """Keep each shape's snapshot hash with the machine it was made on."""
    path = run / 'hashes.json'
    data = json.loads(path.read_text()) if path.exists() else {
        'machine': platform.node(), 'os': f'{platform.system()} {platform.release()}',
        'python': platform.python_version(), 'hashes': {}}
    data['hashes'][shape] = digest
    path.write_text(json.dumps(data, indent=1) + '\n')


def compare_hashes(a: Path, b: Path) -> List[str]:
    """Lines saying, shape by shape, whether two machines' snapshots match."""
    def load(p: Path) -> dict:
        p = Path(p)
        return json.loads((p / 'hashes.json' if p.is_dir() else p).read_text())
    x, y = load(a), load(b)
    lines = [f"{x.get('os')} on {x.get('machine')}  vs  {y.get('os')} on {y.get('machine')}"]
    for shape in sorted(set(x['hashes']) | set(y['hashes'])):
        h1, h2 = x['hashes'].get(shape), y['hashes'].get(shape)
        verdict = 'equal' if h1 and h1 == h2 else ('only one side' if not (h1 and h2) else 'DIFFERENT')
        lines.append(f'{shape:<12} {h1 or "-":<18} {h2 or "-":<18} {verdict}')
    return lines


def snap(path: str, max_mb: Optional[float] = None) -> dict:
    """What `python -m catena_bench.reuse snap PATH` prints: one snapshot, timed."""
    from catena.lib import snapshot
    t0 = time.perf_counter()
    try:
        s = snapshot.collect(Path(path), max_mb=max_mb or snapshot.DEFAULT_MAX_MB)
    except snapshot.SnapshotTooBig as e:
        return {'refused': str(e), 'seconds': round(time.perf_counter() - t0, 4)}
    return {'seconds': round(time.perf_counter() - t0, 4), 'hash': s.hash,
            'files': len(s.files), 'bytes': s.bytes, 'archive': len(s.archive)}


if __name__ == '__main__':          # python -m catena_bench.reuse snap PATH
    if len(sys.argv) == 3 and sys.argv[1] == 'snap':
        print(json.dumps(snap(sys.argv[2])))
    else:
        sys.exit('usage: python -m catena_bench.reuse snap PATH')
