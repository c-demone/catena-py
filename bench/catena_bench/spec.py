# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Experiment files: what each experiment runs, as data.

Three kinds of TOML file live in `bench/experiments/`:

    lab.toml      paths, cluster profiles and partitions, one table per tier
    tools.toml    every tool the plan compares, and the command for each action
    eNN.toml      one experiment: its steps, the data it generates, its pass rules

A value can differ by tier: `reps = { change = 2, nightly = 5, cloud = 3 }`. Strings are
templates: `{name}` is replaced from, in order, the run's own values (`work`, `token`,
`rep`, `run`), the matrix setting, the step's `vars`, the lab tier and `--set name=value`
from the command line. `{{` writes a literal brace.

The schema is kept small on purpose. The LUX bench's spec (lux-bench/src/spec.rs) has the
same shape; this one adds `measure`, because catena's experiments mostly time how fast
Slurm accepts a pipeline rather than how fast bytes move.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

if sys.version_info >= (3, 11):
    import tomllib
else:                                    # Python 3.10
    import tomli as tomllib

BENCH = Path(__file__).resolve().parent.parent      # bench/
EXPERIMENTS = BENCH / 'experiments'
TIERS = ('change', 'nightly', 'cloud')


class SpecError(ValueError):
    """A mistake in an experiment file, said in a way that names the file and field."""


def load_toml(path: Path) -> dict:
    try:
        with open(path, 'rb') as f:
            return tomllib.load(f)
    except FileNotFoundError:
        raise SpecError(f'{path} does not exist') from None
    except tomllib.TOMLDecodeError as e:
        raise SpecError(f'{path}: {e}') from None


def by_tier(value: Any, tier: str) -> Any:
    """`{change = 2, nightly = 5}` -> the value for this tier (None when not given).
    Anything else is returned as it is."""
    if isinstance(value, dict) and value and set(value) <= set(TIERS):
        return value.get(tier)
    return value


_FIELD = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')


def expand(template: Any, values: Dict[str, Any], strict: bool = True) -> Any:
    """Fill `{name}` from values, repeatedly, so a var may use another var.
    A name nobody defines is an error unless strict is False (for --dry-run)."""
    if not isinstance(template, str):
        return template
    text = template.replace('{{', '\0').replace('}}', '\1')
    for _ in range(10):                  # vars referring to vars, never a loop
        def repl(m):
            key = m.group(1)
            if key in values and values[key] is not None:
                return str(values[key])
            if strict:
                raise SpecError(f'{{{key}}} is not defined (in {template!r})')
            return m.group(0)
        new = _FIELD.sub(repl, text)
        if new == text:
            break
        text = new
    return text.replace('\0', '{').replace('\1', '}')


#: how a step measures (runner.py and reuse.py say what each does)
MEASURES = ('wall', 'accepted', 'complete', 'watch', 'fault', 'retry', 'snapshot', 'api',
            'streams', 'ha', 'roundtrip', 'seal', 'parts', 'contract', 'recommend',
            'replay', 'jump')


@dataclass
class Step:
    id: str
    title: str
    tools: List[str]
    action: str = 'submit'               # which command of each tool to run
    measure: str = 'wall'                # one of MEASURES
    reps: int = 5
    warmup: int = 1
    tiers: Optional[List[str]] = None
    matrix: Dict[str, List[Any]] = field(default_factory=dict)
    vars: Dict[str, Any] = field(default_factory=dict)
    requires: List[str] = field(default_factory=list)
    before: List[str] = field(default_factory=list)   # once, before the step
    after: List[str] = field(default_factory=list)    # once, after the step
    sdiag: bool = False                  # record the scheduler's RPC counts per run
    timeout: float = 600.0               # seconds a single run may take
    raw: dict = field(default_factory=dict)


@dataclass
class Experiment:
    id: str
    title: str
    tiers: List[str]
    seed: int
    steps: List[Step]
    data: List[dict] = field(default_factory=list)
    rules: List[dict] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    path: Optional[Path] = None

    def step(self, step_id: str) -> Step:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise SpecError(f"{self.id} has no step {step_id!r}: "
                        f"it has {', '.join(s.id for s in self.steps)}")


def experiment_path(exp_id: str, root: Path = EXPERIMENTS) -> Path:
    """E2, e2, e02 -> experiments/e02.toml."""
    m = re.fullmatch(r'[eE](\d+)', exp_id.strip())
    if not m:
        raise SpecError(f'{exp_id!r} is not an experiment id (E1 … E12)')
    return root / f'e{int(m.group(1)):02d}.toml'


def load_experiment(exp_id: str, tier: str, root: Path = EXPERIMENTS) -> Experiment:
    """Read eNN.toml and resolve every per-tier value for `tier`."""
    path = experiment_path(exp_id, root)
    raw = load_toml(path)
    for key in ('id', 'title', 'steps'):
        if key not in raw:
            raise SpecError(f'{path}: missing {key!r}')
    steps = []
    for s in raw['steps']:
        where = f"{path.name} step {s.get('id', '?')!r}"
        if 'id' not in s or 'tools' not in s:
            raise SpecError(f'{where}: a step needs an id and tools')
        measure = by_tier(s.get('measure', 'wall'), tier)
        if measure not in MEASURES:
            raise SpecError(f"{where}: measure must be one of {', '.join(MEASURES)}, "
                            f"not {measure!r}")
        matrix = {k: by_tier(v, tier) for k, v in (s.get('matrix') or {}).items()}
        for k, v in matrix.items():
            if v is not None and not isinstance(v, list):
                matrix[k] = [v]
        steps.append(Step(
            id=s['id'], title=s.get('title', s['id']), tools=list(s['tools']),
            # the command each tool runs: watch steps run `watch`, fault steps `start`
            # (retry steps run each tool's phases, snapshot steps its `snapshot`)
            action=s.get('action', {'watch': 'watch', 'fault': 'start', 'retry': 'first',
                                    'snapshot': 'snapshot', 'api': 'serve',
                                    'streams': 'serve', 'ha': 'replica',
                                    'roundtrip': 'roundtrip', 'seal': 'seal', 'parts': 'parts',
                                    'contract': 'contract', 'recommend': 'recommend',
                                    'replay': 'replay', 'jump': 'jump'}.get(measure, 'submit')),
            measure=measure,
            reps=int(by_tier(s.get('reps', 5), tier) or 0),
            warmup=int(by_tier(s.get('warmup', 1), tier) or 0),
            tiers=s.get('tiers'),
            matrix={k: v for k, v in matrix.items() if v is not None},
            vars={k: by_tier(v, tier) for k, v in (s.get('vars') or {}).items()},
            requires=list(s.get('requires') or []),
            before=list(s.get('before') or []), after=list(s.get('after') or []),
            sdiag=bool(s.get('sdiag', False)),
            timeout=float(by_tier(s.get('timeout', 600), tier) or 600),
            raw=s))
    data = []
    for d in raw.get('data') or []:
        data.append({k: by_tier(v, tier) if k != 'args' else
                     {ak: by_tier(av, tier) for ak, av in v.items()} for k, v in d.items()})
    return Experiment(id=raw['id'], title=raw['title'], tiers=list(raw.get('tiers', TIERS)),
                      seed=int(raw.get('seed', 0)), steps=steps, data=data,
                      rules=list(raw.get('rules') or []), raw=raw, path=path)


def load_lab(tier: str, root: Path = EXPERIMENTS) -> Dict[str, Any]:
    """The lab's values for one tier, with `bench` (this folder) added."""
    raw = load_toml(root / 'lab.toml')
    tiers = raw.get('tiers') or {}
    if tier not in tiers:
        raise SpecError(f"lab.toml has no tier {tier!r}: it has {', '.join(tiers)}")
    values = {**(raw.get('defaults') or {}), **tiers[tier]}
    values.setdefault('bench', str(BENCH))
    # a Postgres for E6, from the environment so a password needn't be in a file
    if os.environ.get('CATENA_BENCH_POSTGRES'):
        values['postgres'] = os.environ['CATENA_BENCH_POSTGRES']
    values['tier'] = tier
    return values


def load_tools(root: Path = EXPERIMENTS) -> Dict[str, dict]:
    raw = load_toml(root / 'tools.toml')
    return {name: t for name, t in raw.items() if isinstance(t, dict)}
