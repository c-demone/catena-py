# SPDX-License-Identifier: AGPL-3.0-only
import math

import pytest

from catena_bench import stats


def test_percentile_matches_linear_interpolation():
    v = [1, 2, 3, 4, 5]
    assert stats.percentile(v, 50) == 3
    assert stats.percentile(v, 95) == pytest.approx(4.8)
    assert stats.percentile([7], 95) == 7


def test_summary_ignores_failed_measurements():
    s = stats.summarize([1.0, float('nan'), 3.0, None, 'x'])
    assert s.n == 2 and s.median == 2.0
    assert stats.summarize([]) is None


def test_bootstrap_is_repeatable_and_brackets_the_ratio():
    a, b = [2.0, 2.1, 1.9, 2.05, 1.95], [1.0, 1.02, 0.98, 1.01, 0.99]
    r1 = stats.bootstrap_ratio(a, b, resamples=2000)
    r2 = stats.bootstrap_ratio(a, b, resamples=2000)
    assert r1 == r2                                   # fixed seed
    ratio, lo, hi = r1
    assert ratio == pytest.approx(2.0)
    assert lo <= ratio <= hi and hi - lo < 0.3


def test_bootstrap_of_one_value_has_no_interval():
    assert stats.bootstrap_stat([4.0]) == (4.0, 4.0, 4.0)
    assert stats.bootstrap_stat([1.0, 2.0, 3.0], 'max') == (3.0, 3.0, 3.0)


def test_ratio_against_zero():
    ratio, lo, hi = stats.bootstrap_ratio([1.0], [0.0], resamples=10)
    assert math.isinf(ratio)


def test_named_statistics():
    v = [1, 2, 3, 10]
    assert stats.stat(v, 'max') == 10
    assert stats.stat(v, 'sum') == 16
    assert stats.stat(v, 'p50') == 2.5
    with pytest.raises(ValueError):
        stats.stat(v, 'mode')
