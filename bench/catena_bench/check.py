# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""`catena-bench check E2 $RUN`: judge a run against the experiment's pass rules.

Writes `summary.md` (for people: every rule with its verdict, every median and p95, what
was skipped and why) and `summary.json` (the same, for the results paper and CI), and
prints the table. Exits 1 if any rule failed, so CI can gate on it.

Each rule in eNN.toml names a step, a metric, the tool being judged (`subject`) and a bar:

    ratio   subject's median ÷ the `against` tool's median at the same setting, with a
            95% bootstrap interval. better = "lower": pass if the whole interval is at or
            under the bar, fail if the whole interval is over it. better = "higher": the
            other way round. Anything else is inconclusive: more runs are needed.
    max     a statistic of the subject (the median by default, with its interval) must
            stay at or under the bar.
    min     … at or over the bar.
    zero    the values must add up to zero (duplicate jobs, lost jobs, mismatches).

Verdicts: pass, fail, inconclusive, waiting (the catena feature isn't built yet), no-data
(the step didn't run in this tier, or a tool was missing).

The logic is the LUX bench's `lux_report/rules.py`, trimmed to the kinds catena's
experiments use.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .env import read_manifest
from .runner import SAMPLES
from .spec import Experiment
from .stats import bootstrap_ratio, bootstrap_stat, summarize

Key = Tuple[Tuple[str, str], ...]


def setting_key(setting: Optional[dict]) -> Key:
    return tuple(sorted((str(k), str(v)) for k, v in (setting or {}).items()))


def fmt_setting(key: Key) -> str:
    return ', '.join(f'{k}={v}' for k, v in key) if key else 'all'


def fmt(x: Optional[float]) -> str:
    if x is None:
        return '—'
    if x == 0:
        return '0'
    a = abs(x)
    if a >= 100:
        return f'{x:,.0f}'
    return f'{x:.3g}'


class Samples:
    """samples.jsonl, indexed by (step, tool, metric) -> {setting: [values]}."""

    def __init__(self, run: Path):
        self.values: Dict[Tuple[str, str, str], Dict[Key, List[float]]] = \
            defaultdict(lambda: defaultdict(list))
        self.skips: Dict[Tuple[str, Optional[str]], str] = {}
        self.failed: List[dict] = []
        path = Path(run) / SAMPLES
        if not path.exists():
            return
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if 'skip' in r:
                self.skips[(r['step'], r.get('tool'))] = r['skip']
            elif 'failed' in r:
                if not r.get('warmup'):
                    self.failed.append(r)
            elif not r.get('warmup') and isinstance(r.get('value'), (int, float)):
                self.values[(r['step'], r['tool'], r['metric'])][
                    setting_key(r.get('setting'))].append(float(r['value']))

    def get(self, step: str, tool: str, metric: str, where: Optional[dict] = None
            ) -> Dict[Key, List[float]]:
        found = self.values.get((step, tool, metric), {})
        if not where:
            return dict(found)
        want = {str(k): str(v) for k, v in where.items()}
        return {k: v for k, v in found.items()
                if all(dict(k).get(wk) == wv for wk, wv in want.items())}

    def skipped(self, step: str, tool: str) -> Optional[str]:
        return self.skips.get((step, tool)) or self.skips.get((step, None))


@dataclass
class Verdict:
    id: str
    status: str            # decided | proposed (from the test plan)
    text: str
    verdict: str           # pass | fail | inconclusive | waiting | no-data
    reason: str = ''
    rows: List[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


RANK = {'fail': 0, 'inconclusive': 1, 'pass': 2}


def judge(rule: dict, samples: Samples, exp: Experiment, tier: str) -> Verdict:
    v = Verdict(rule['id'], rule.get('status', 'proposed'), rule['text'], 'no-data')
    kind = rule.get('kind', 'ratio')
    step_id, metric, subject = rule['step'], rule['metric'], rule['subject']
    step = next((s for s in exp.steps if s.id == step_id), None)
    if step is not None and step.tiers and tier not in step.tiers:
        v.reason = f"step {step_id} runs in the {' and '.join(step.tiers)} tier, not {tier}"
        return v
    got = samples.get(step_id, subject, metric, rule.get('where'))
    if not got:
        why = samples.skipped(step_id, subject)
        if why and why.startswith('not built yet'):
            v.verdict = 'waiting'
        v.reason = why or f'no {metric} values for {subject} in step {step_id}'
        return v

    bar, better = rule.get('bar'), rule.get('better', 'lower')
    for key, vals in sorted(got.items()):
        row = {'setting': fmt_setting(key), 'n': len(vals)}
        if kind == 'ratio':
            against = rule['against']
            base = samples.get(step_id, against, metric).get(key, [])
            if not base:
                row.update(verdict='no-data', detail=f'no {against} values at this setting')
                v.rows.append(row)
                continue
            r, lo, hi = bootstrap_ratio(vals, base)
            if better == 'higher':
                verdict = 'pass' if lo >= bar else 'fail' if hi < bar else 'inconclusive'
            else:
                verdict = 'pass' if hi <= bar else 'fail' if lo > bar else 'inconclusive'
            row.update(value=r, low=lo, high=hi, verdict=verdict,
                       detail=f'{fmt(r)}× ({fmt(lo)}–{fmt(hi)}) of {against}')
        elif kind in ('max', 'min'):
            x, lo, hi = bootstrap_stat(vals, rule.get('stat', 'median'))
            if kind == 'max':
                verdict = 'pass' if hi <= bar else 'fail' if lo > bar else 'inconclusive'
            else:
                verdict = 'pass' if lo >= bar else 'fail' if hi < bar else 'inconclusive'
            interval = f' ({fmt(lo)}–{fmt(hi)})' if lo != hi else ''
            row.update(value=x, low=lo, high=hi, verdict=verdict, detail=f'{fmt(x)}{interval}')
        elif kind == 'zero':
            total = sum(vals)
            row.update(value=total, verdict='pass' if total == 0 else 'fail',
                       detail=f'{fmt(total)} in {len(vals)} runs')
        else:
            row.update(verdict='no-data', detail=f'unknown rule kind {kind!r}')
        v.rows.append(row)

    judged = [r['verdict'] for r in v.rows if r['verdict'] in RANK]
    if judged:
        v.verdict = min(judged, key=RANK.get)    # the weakest setting decides
    return v


def check(exp: Experiment, run: Path) -> Tuple[List[Verdict], str, dict]:
    """Judge every rule. Returns (verdicts, markdown, json-able summary)."""
    run = Path(run).resolve()
    manifest = read_manifest(run)
    tier = manifest.get('tier', 'change')
    samples = Samples(run)
    verdicts = [judge(rule, samples, exp, tier) for rule in exp.rules]

    # medians and p95 of every measured metric, for the tables
    measured = []
    for (step, tool, metric), by_setting in sorted(samples.values.items()):
        for key, vals in sorted(by_setting.items()):
            s = summarize(vals)
            if s:
                measured.append({'step': step, 'tool': tool, 'metric': metric,
                                 'setting': fmt_setting(key), **s.as_dict()})

    c = manifest.get('cluster', {})
    md = [f'# {exp.id} · {exp.title}', '',
          f"Run `{run.name}` · tier **{tier}** · catena `{manifest.get('catena_commit')}` · "
          f"Slurm {c.get('slurm') or '?'} · API {c.get('api_used') or '?'} · "
          f"{c.get('nodes') or '?'} node{'' if c.get('nodes') == 1 else 's'}"
          f"{' (simulated)' if c.get('simulated') else ''}", '',
          '## Pass rules', '',
          '| Rule | Status | Verdict | Result |', '| --- | --- | --- | --- |']
    for v in verdicts:
        result = '; '.join(f"{r['setting']}: {r.get('detail', '')}" for r in v.rows) or v.reason
        md.append(f'| {v.id} {v.text} | {v.status} | **{v.verdict}** | {result} |')
    md += ['', '## Measurements', '',
           '| Step | Tool | Setting | Metric | n | Median | p95 | Min | Max |',
           '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for m in measured:
        md.append(f"| {m['step']} | {m['tool']} | {m['setting']} | {m['metric']} | {m['n']} | "
                  f"{fmt(m['median'])} | {fmt(m['p95'])} | {fmt(m['min'])} | {fmt(m['max'])} |")
    if samples.skips:
        md += ['', '## Skipped', '']
        md += [f"- {step} · {tool or 'every tool'}: {why}"
               for (step, tool), why in sorted(samples.skips.items(), key=str)]
    if samples.failed:
        md += ['', '## Runs that failed', '',
               'Each has its log in `logs/<step>/`.', '']
        md += [f"- {r['step']} · {r['tool']} · {fmt_setting(setting_key(r.get('setting')))} · "
               f"rep {r['rep'] + 1}: {r['failed']}" for r in samples.failed]
    md.append('')
    summary = {'experiment': exp.id, 'run': run.name, 'tier': tier,
               'verdicts': [v.as_dict() for v in verdicts], 'measured': measured,
               'skipped': [{'step': s, 'tool': t, 'reason': w}
                           for (s, t), w in samples.skips.items()],
               'failed': samples.failed}
    return verdicts, '\n'.join(md), summary


def write(exp: Experiment, run: Path) -> Tuple[List[Verdict], str]:
    verdicts, md, summary = check(exp, run)
    (Path(run) / 'summary.md').write_text(md)
    (Path(run) / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n')
    notes = Path(run) / 'notes.md'
    if not notes.exists():
        notes.write_text(f'# {exp.id} notes\n\nWhat was observed that isn\'t a number.\n')
    return verdicts, md
