# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""The statistics the test plan asks for (booklet section 2, "Rules for honest numbers").

- Report the median, the 95th percentile and the spread; never the best run.
- Judge catena by the ratio of its median to the baseline's, with a 95% bootstrap interval.
- A pass needs the whole interval to clear the bar.

The bootstrap: from the n measured values of each tool, draw n values with replacement,
take the median of each draw, divide, and repeat 10,000 times. The middle 95% of those
ratios is the interval. With five runs per tool the interval is wide, and that is honest:
a result whose whole interval can't clear the bar is "inconclusive", not a pass.

This is a port of the LUX bench's `lux_report/stats.py` to the standard library, so the
harness installs with nothing heavier than PyYAML (it runs on cluster login nodes and in
the dev/slurm container, where numpy may not be).
"""
from __future__ import annotations

import math
import random
import statistics
from dataclasses import asdict, dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

RESAMPLES = 10_000
SEED = 20270101  # fixed, so the same results always give the same intervals


def _clean(values: Iterable[float]) -> List[float]:
    """Finite floats only: a failed measurement is recorded as NaN and never judged."""
    out = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            out.append(f)
    return out


def percentile(values: Sequence[float], q: float) -> float:
    """The q-th percentile (0-100) with linear interpolation, as numpy's default does."""
    v = sorted(values)
    if not v:
        raise ValueError('no values')
    if len(v) == 1:
        return v[0]
    pos = (len(v) - 1) * q / 100
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


@dataclass
class Summary:
    n: int
    median: float
    p5: float
    p95: float
    min: float
    max: float

    def as_dict(self) -> dict:
        return asdict(self)


def summarize(values: Iterable[float]) -> Optional[Summary]:
    v = _clean(values)
    if not v:
        return None
    return Summary(n=len(v), median=statistics.median(v), p5=percentile(v, 5),
                   p95=percentile(v, 95), min=min(v), max=max(v))


def stat(values: Iterable[float], name: str = 'median') -> float:
    """One named statistic: median, mean, min, max, sum, or pNN (a percentile)."""
    v = _clean(values)
    if not v:
        raise ValueError('no values')
    if name == 'median':
        return statistics.median(v)
    if name == 'mean':
        return statistics.fmean(v)
    if name == 'min':
        return min(v)
    if name == 'max':
        return max(v)
    if name == 'sum':
        return math.fsum(v)
    if name.startswith('p'):
        return percentile(v, float(name[1:]))
    raise ValueError(f'unknown statistic {name!r}')


def _boot_medians(rng: random.Random, v: List[float], resamples: int) -> List[float]:
    n = len(v)
    return [statistics.median(rng.choices(v, k=n)) for _ in range(resamples)]


def bootstrap_ratio(a: Iterable[float], b: Iterable[float], resamples: int = RESAMPLES,
                    seed: int = SEED, level: float = 0.95) -> Tuple[float, float, float]:
    """median(a) / median(b) and its bootstrap interval: (ratio, low, high)."""
    a, b = _clean(a), _clean(b)
    if not a or not b:
        raise ValueError('both sides need at least one value')
    rng = random.Random(seed)
    ma = _boot_medians(rng, a, resamples)
    mb = _boot_medians(rng, b, resamples)
    ratios = [x / y for x, y in zip(ma, mb) if y != 0]
    mb_point = statistics.median(b)
    point = statistics.median(a) / mb_point if mb_point else math.inf
    if not ratios:
        return point, math.inf, math.inf
    tail = (1 - level) / 2 * 100
    return point, percentile(ratios, tail), percentile(ratios, 100 - tail)


def bootstrap_stat(a: Iterable[float], name: str = 'median', resamples: int = RESAMPLES,
                   seed: int = SEED, level: float = 0.95) -> Tuple[float, float, float]:
    """A statistic of one sample and, for the median, its bootstrap interval."""
    a = _clean(a)
    if name != 'median' or len(a) < 2:
        x = stat(a, name)
        return x, x, x
    rng = random.Random(seed)
    meds = _boot_medians(rng, a, resamples)
    tail = (1 - level) / 2 * 100
    return statistics.median(a), percentile(meds, tail), percentile(meds, 100 - tail)
