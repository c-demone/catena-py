# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Submit limits: which clusters and partitions someone may use, the most a job of theirs
may ask for, and how far automatic tuning may go for them.

A multi-user server (`catena serve` with a sign-in plug-in such as catena-enterprise)
decides who gets which limits: it sets POLICY['limits'] (catena.server.app) to a
function from the signed-in Principal to a Limits, or None for no limits. catena then
checks every submit and retry against them, after the manifest's jobs are built (so
`--partition` and `optimize: auto` are counted) and before anything reaches Slurm.

    Limits(clusters=['hpc'], partitions=['cpu', 'debug'],
           max={'cpus': 64, 'memory_mb': 256000, 'time_minutes': 2880, 'gpus': 0},
           optimize={'memory_mb': {'max': 128000}})

A field left as None doesn't limit anything. `optimize` has the shape of a cluster
profile's `optimize_limits`; where both are set, tuning stays inside both.

A single-user catena (the CLI, `catena serve` with its token) has no limits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

#: what `max` may limit, per job (a job array's limits are per task)
MAX_KEYS = ('cpus', 'memory_mb', 'time_minutes', 'nodes', 'gpus')
OPTIMIZE_KEYS = ('memory_mb', 'time_minutes', 'cpus')


class LimitError(PermissionError):
    """A submit that goes past the signed-in user's limits (HTTP 403)."""

    def __init__(self, problems: List[str]):
        self.problems = problems
        super().__init__('over your limits on this server: ' + '; '.join(problems))


@dataclass
class Limits:
    clusters: Optional[List[str]] = None
    partitions: Optional[List[str]] = None
    max: Dict[str, float] = field(default_factory=dict)
    optimize: Dict[str, Dict[str, float]] = field(default_factory=dict)

    def __post_init__(self):
        for key in self.max:
            if key not in MAX_KEYS:
                raise ValueError(f"limits: max covers {', '.join(MAX_KEYS)}, not '{key}'")
        for key, bounds in self.optimize.items():
            if key not in OPTIMIZE_KEYS or set(bounds) - {'min', 'max'}:
                raise ValueError(f"limits: optimize.{key} isn't one of "
                                 f"{', '.join(OPTIMIZE_KEYS)} with min and max")

    @classmethod
    def from_dict(cls, d: Optional[Dict[str, Any]]) -> "Limits":
        d = d or {}
        unknown = set(d) - {'clusters', 'partitions', 'max', 'optimize'}
        if unknown:
            raise ValueError(f"limits: unknown {', '.join(sorted(unknown))}")
        return cls(clusters=_names(d.get('clusters')), partitions=_names(d.get('partitions')),
                   max=dict(d.get('max') or {}), optimize=dict(d.get('optimize') or {}))

    def to_dict(self) -> Dict[str, Any]:
        return {'clusters': self.clusters, 'partitions': self.partitions,
                'max': self.max, 'optimize': self.optimize}

    @property
    def unlimited(self) -> bool:
        return (self.clusters is None and self.partitions is None and not self.max
                and not self.optimize)


def _names(v) -> Optional[List[str]]:
    if v is None:
        return None
    return [str(x) for x in ([v] if isinstance(v, str) else v)]


def combine(limits: Iterable[Optional[Limits]]) -> Optional[Limits]:
    """
    The limits of someone with several roles: each role grants, so they get the most
    generous of them. A field that one role leaves unlimited is unlimited; lists are
    joined; numbers take the highest. None (no roles with limits) stays None.
    """
    given = [lim for lim in limits if lim is not None]
    if not given:
        return None
    if any(lim.unlimited for lim in given):
        return Limits()

    def lists(name):
        values = [getattr(lim, name) for lim in given]
        if any(v is None for v in values):
            return None
        return sorted({x for v in values for x in v})

    def highest(dicts: List[Dict[str, Any]], key):
        # unlimited as soon as one role doesn't set the key
        values = [d.get(key) for d in dicts]
        return None if any(v is None for v in values) else max(values)

    maxes = {}
    for key in MAX_KEYS:
        v = highest([lim.max for lim in given], key)
        if v is not None:
            maxes[key] = v
    optimize: Dict[str, Dict[str, float]] = {}
    for key in OPTIMIZE_KEYS:
        tops = highest([lim.optimize.get(key, {}) for lim in given], 'max')
        bottoms = [lim.optimize.get(key, {}).get('min') for lim in given]
        bounds = {}
        if tops is not None:
            bounds['max'] = tops
        if all(b is not None for b in bottoms):
            bounds['min'] = min(bottoms)
        if bounds:
            optimize[key] = bounds
    return Limits(clusters=lists('clusters'), partitions=lists('partitions'),
                  max=maxes, optimize=optimize)


def tightest(*bounds: Optional[Dict[str, Dict[str, float]]]) -> Dict[str, Dict[str, float]]:
    """Tuning bounds inside all of `bounds` (a cluster's optimize_limits and a user's)."""
    out: Dict[str, Dict[str, float]] = {}
    for b in bounds:
        for key, lim in (b or {}).items():
            o = out.setdefault(key, {})
            if 'max' in lim:
                o['max'] = min(o.get('max', lim['max']), lim['max'])
            if 'min' in lim:
                o['min'] = max(o.get('min', lim['min']), lim['min'])
    return out


# ---------- checking ----------

_GPU = re.compile(r'(?:^|,)\s*(?:gres/)?gpu(?::[\w.-]+)?:(\d+)', re.IGNORECASE)


def gpus(opts: Dict[str, Any]) -> int:
    """GPUs one job (or array task) asks for per node, from gres / tres_per_* fields.
    A bare 'gpu' (no count) is one."""
    total = 0
    for name in ('gres', 'tres_per_node', 'tres_per_job', 'tres_per_task'):
        value = opts.get(name)
        if not value:
            continue
        found = _GPU.findall(str(value))
        if found:
            total = max(total, sum(int(n) for n in found))
        elif re.search(r'(?:^|,)\s*(?:gres/)?gpu\s*(?:,|$)', str(value), re.I):
            total = max(total, 1)
    return total


def check_cluster(limits: Optional[Limits], cluster: Optional[str]) -> None:
    """Refuse a cluster profile the user may not use."""
    if limits is None or limits.clusters is None:
        return
    if cluster not in limits.clusters:
        allowed = ', '.join(limits.clusters) or 'none'
        raise LimitError([f"cluster '{cluster}' isn't one of yours (allowed: {allowed})"])


def check_job(limits: Optional[Limits], job: str, opts: Dict[str, Any],
              requested: Dict[str, Any]) -> List[str]:
    """What is wrong with one job's final sbatch options (tuning applied), as sentences.
    `requested` is catena.insights.requested_from(opts)."""
    if limits is None:
        return []
    problems: List[str] = []
    if limits.partitions is not None:
        part = opts.get('partition')
        allowed = ', '.join(limits.partitions) or 'none'
        if not part:
            # the cluster's default partition isn't known before Slurm picks it
            problems.append(f"{job}: name a partition (allowed: {allowed})")
        else:
            # Slurm takes a comma-separated list: every one must be allowed
            bad = [p for p in str(part).split(',') if p.strip() not in limits.partitions]
            if bad:
                problems.append(f"{job}: partition {','.join(bad)} isn't one of yours "
                                f"(allowed: {allowed})")
    asked = {'cpus': requested.get('cpus') or 1,
             'memory_mb': requested.get('memory_mb'),
             'time_minutes': requested.get('time_minutes'),
             'nodes': _nodes(opts.get('nodes')),
             'gpus': gpus(opts)}
    units = {'memory_mb': ' MB', 'time_minutes': ' minutes'}
    for key, top in limits.max.items():
        value = asked.get(key)
        if value is None:
            if key in ('memory_mb', 'time_minutes'):
                # unset means the partition's default, which may be over the limit
                problems.append(f"{job}: set {_field(key)} (your limit is "
                                f"{_num(top)}{units[key]})")
            continue
        if value > top:
            problems.append(f"{job}: {_field(key)} {_num(value)}{units.get(key, '')} is over "
                            f"your limit of {_num(top)}{units.get(key, '')}")
    return problems


def _nodes(v) -> Optional[int]:
    """The most nodes a `nodes` value can mean: 2, '2', '2-4' (the top of a range)."""
    if v in (None, ''):
        return None
    text = str(v).split(':')[0]
    try:
        return int(text.split('-')[-1])
    except ValueError:
        return None


def _field(key: str) -> str:
    return {'cpus': 'cpus_per_task', 'memory_mb': 'memory', 'time_minutes': 'time_limit',
            'nodes': 'nodes', 'gpus': 'GPUs'}[key]


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)
