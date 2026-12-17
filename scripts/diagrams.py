#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The docs site's hand-drawn diagrams, in the Catena Design System's colours, as a
light and a dark SVG each (Material shows one or the other with #only-light /
#only-dark). Edit the drawings here and run:

    python scripts/diagrams.py          # writes docs/images/diagrams/*.svg

Boxes are placed by hand: widths follow the text (about 7.4 px a character for a
13 px bold name, 6.2 for an 11.5 px line), so check new words fit their box.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Sequence

OUT = Path(__file__).resolve().parents[1] / 'docs' / 'images' / 'diagrams'

# Catena Design System tokens (tokens.json)
THEMES: Dict[str, Dict[str, str]] = {
    'light': {'bg': '#ffffff', 'text': '#0f1622', 'muted': '#4e5d6e', 'line': '#213c5e',
              'border': '#d0d8e4', 'band': '#eef1f5', 'accent': '#0a7396',
              'accent_fill': '#e1f4fa'},
    'dark': {'bg': '#10141b', 'text': '#e6eaf0', 'muted': '#8a9aab', 'line': '#3b6496',
             'border': '#2a3340', 'band': '#0a0c10', 'accent': '#18c3ef',
             'accent_fill': '#0e2a35'},
}
FONT = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"


def esc(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


class Svg:
    def __init__(self, w: int, h: int, title: str, t: Dict[str, str]):
        self.w, self.h, self.t = w, h, t
        self.parts: List[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" '
            f'height="{h}" role="img" aria-label="{esc(title)}" font-family="{FONT}" '
            f'font-size="13">',
            f'<title>{esc(title)}</title>',
            '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
            f'markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" '
            f'fill="{t["line"]}"/></marker></defs>',
            f'<rect width="{w}" height="{h}" rx="12" fill="{t["bg"]}"/>']

    def title(self, text: str):
        self.text(24, 34, text, size=15, weight=600)

    def text(self, x, y, s, size=13, weight=400, muted=False, anchor='start'):
        fill = self.t['muted'] if muted else self.t['text']
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                          f'fill="{fill}" text-anchor="{anchor}">{esc(s)}</text>')

    def box(self, x, y, w, h, name: str, lines: Sequence[str] = (), accent=False,
            dashed=False, band=False, center=False):
        t = self.t
        fill = t['accent_fill'] if accent else (t['band'] if band else 'none')
        stroke = t['accent'] if accent else t['border'] if band else t['line']
        dash = ' stroke-dasharray="4 3"' if dashed else ''
        sw = 2 if accent else 1.25
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" '
                          f'stroke="{stroke}" stroke-width="{sw}"{dash}/>')
        if center:
            cx = x + w / 2
            self.text(cx, y + (h / 2 - 8 * len(lines)) + 4, name, weight=600, anchor='middle')
            for i, line in enumerate(lines):
                self.text(cx, y + h / 2 - 8 * len(lines) + 22 + 16 * i, line, size=11.5,
                          muted=True, anchor='middle')
            return
        self.text(x + 16, y + 24, name, weight=600)
        for i, line in enumerate(lines):
            self.text(x + 16, y + 40 + 16 * i, line, size=11.5, muted=True)

    def arrow(self, d: str, dashed=False, both=False):
        dash = ' stroke-dasharray="4 3"' if dashed else ''
        start = ' marker-start="url(#a)"' if both else ''
        self.parts.append(f'<path d="{d}" fill="none" stroke="{self.t["line"]}" '
                          f'stroke-width="1.25"{dash}{start} marker-end="url(#a)"/>')

    def rule(self, y):
        self.parts.append(f'<line x1="24" x2="{self.w - 24}" y1="{y}" y2="{y}" '
                          f'stroke="{self.t["border"]}"/>')

    def render(self) -> str:
        return '\n'.join(self.parts + ['</svg>']) + '\n'


# ---------- the drawings ----------

def system(t) -> Svg:
    s = Svg(760, 500, 'Every client goes through catena serve; only it talks to Slurm', t)
    s.title('Every client goes through catena serve; only it talks to Slurm')
    clients = [('catena-app desktop', 'bundles catena serve', True),
               ('catena-app web', 'on a team server', False),
               ('VS Code extension', 'same HTTP API', False),
               ('CLI and monitor', 'use the library', False)]
    for i, (name, line, acc) in enumerate(clients):
        s.box(24 + 176 * i, 64, 160, 72, name, [line], accent=acc, center=True)
        s.arrow(f'M{104 + 176 * i} 136V174')
    s.box(24, 176, 712, 128, '', band=True)
    s.text(40, 200, 'catena-py: the library and catena serve', weight=600)
    s.box(40, 216, 320, 72, 'HTTP API, live streams',
          ['runs, logs, clusters, manifests, /me', 'the only part that talks to Slurm'])
    s.box(376, 216, 320, 72, 'Enterprise plug-in (optional)',
          ['single sign-on, users and roles,', 'credential vault, Postgres store'], dashed=True)
    for x in (104, 456, 632):
        s.arrow(f'M{x} 304V350')
    s.text(112, 332, 'JWT, as the user', size=11.5, muted=True)
    s.box(24, 352, 160, 88, 'Slurm cluster',
          ['slurmrestd; jobs run', "as the user's account", 'Lux data stays there'])
    s.box(200, 352, 160, 88, 'GitHub', ['task code, cloned', "at the run's commit"])
    s.box(376, 352, 160, 88, 'Identity provider',
          ['Entra ID, Okta,', 'Keycloak, Google', 'checks every sign-in'])
    s.box(552, 352, 160, 88, 'Postgres', ['runs and users', 'on team servers'])
    s.arrow('M104 440V456H280V442')
    s.text(192, 478, 'jobs clone task code', size=11.5, muted=True, anchor='middle')
    return s


def identity(t) -> Svg:
    s = Svg(760, 404, 'Every sign-in ends at a real Slurm account', t)
    s.title('Every sign-in ends at a real Slurm account')
    rows = [
        (('Desktop,', 'cluster tokens'),
         ('You, in the app', ['no sign-in needed']),
         ("The cluster's token", ['pasted once, or scontrol', 'over ssh; in the keychain']),
         ('slurmrestd', ['runs the job as', "the token's user"])),
        (('Desktop, cluster', 'trusts the SSO'),
         ('Browser sign-in', ['Entra ID, Okta, any', 'OpenID Connect']),
         ('The SSO token, as is', ['Slurm checks it with the', "provider's keys (auth/jwt)"]),
         ('slurmrestd', ['runs the job as', 'the user claim'])),
        (('Team server', '(enterprise)'),
         ('Browser sign-in', ["the team's provider"]),
         ('Team catena serve', ['maps the sign-in to its', 'slurm_user and checks',
                                'the account exists']),
         ('slurmrestd', ['operator token and', 'user name, or the', "user's own token"])),
    ]
    for i, (label, a, b, c) in enumerate(rows):
        y = 64 + 112 * i
        if i:
            s.rule(y - 12)
        s.text(24, y + 36, label[0], weight=600)
        s.text(24, y + 54, label[1], weight=600)
        s.box(200, y, 160, 88, *a)
        s.box(384, y, 184, 88, *b)
        s.box(592, y, 144, 88, *c, accent=True)
        s.arrow(f'M360 {y + 44}H382')
        s.arrow(f'M568 {y + 44}H590')
    return s


def app(t) -> Svg:
    s = Svg(760, 344, 'Inside the desktop app, main starts and guards everything the page uses', t)
    s.title('Inside the desktop app, main starts and guards everything the page uses')
    s.box(24, 56, 712, 140, '', band=True)
    s.text(40, 80, 'catena-app (Electron)', weight=600)
    s.box(40, 92, 216, 88, 'renderer (the window)',
          ['React UI and the canvas;', 'the catena TypeScript client', 'no Node, no secrets'],
          accent=True)
    s.box(272, 92, 200, 88, 'preload', ['a small typed bridge:', 'connections, sign-in,',
                                        'sidecar status'])
    s.box(488, 92, 232, 88, 'main (Node)', ['starts catena serve and',
                                           'code-server; runs SSO sign-in;',
                                           'keeps tokens in the keychain'])
    s.arrow('M258 136H270', both=True)
    s.arrow('M474 136H486', both=True)
    s.arrow('M148 180V242')
    s.text(140, 232, 'HTTP, SSE', size=11.5, muted=True, anchor='end')
    s.arrow('M496 180V212H200V242')
    s.arrow('M516 180V228H372V242')
    s.arrow('M560 180V242')
    s.arrow('M672 180V242')
    s.box(40, 244, 216, 72, 'catena serve (sidecar)', ['the bundled catena, on a',
                                                      'random port, with a token'])
    s.box(272, 244, 200, 72, 'code-server', ['the editor, in a tab;', 'Open Remote - SSH'])
    s.box(488, 244, 104, 72, 'Keychain', ['tokens'], center=True)
    s.box(608, 244, 128, 72, 'System browser', ['SSO sign-in'], center=True)
    return s


def label(s: Svg, x, y, text, anchor='middle'):
    s.text(x, y, text, size=11.5, muted=True, anchor=anchor)


def pipeline(t) -> Svg:
    s = Svg(760, 252, 'Each task runs in its own language; outputs go to the tasks that read them', t)
    s.title('Each task runs in its own language; outputs go to the tasks that read them')
    s.box(40, 100, 160, 72, 'clean', ['Python'], center=True)
    s.box(300, 60, 160, 72, 'model', ['R'], center=True)
    s.box(560, 128, 160, 72, 'report', ['bash'], center=True, accent=True)
    s.arrow('M200 120H248V96H298')
    label(s, 252, 86, 'rates')
    s.arrow('M200 152H240V184H558')
    label(s, 400, 176, 'rates')
    s.arrow('M460 96H520V148H558')
    label(s, 532, 88, 'fit')
    label(s, 380, 232, 'An arrow is a Lux output: the reader starts only after the writer succeeds.')
    return s


def lux_handoff(t) -> Svg:
    s = Svg(760, 236, 'A task writes an output; the next task reads it from the shared filesystem', t)
    s.title('A task writes an output; the next task reads it from the shared filesystem')
    s.box(24, 76, 176, 88, 'clean · Python', ['lux.put_table(', "  'rates', table)"])
    s.box(272, 64, 216, 112, 'shared filesystem', ['lux_root/run_id/clean/rates/',
                                                   '  _lux.json', '  part-0.parquet'],
          accent=True)
    s.box(560, 76, 176, 88, 'model · R', ['arrow::open_dataset(', '  Sys.getenv(...))'])
    s.arrow('M200 120H270')
    label(s, 236, 54, 'LUX_OUT_RATES')
    s.arrow('M488 120H558')
    label(s, 524, 54, 'LUX_IN_RATES')
    for x in (236, 524):                    # leader from the label to its arrow
        s.parts.append(f'<line x1="{x}" x2="{x}" y1="60" y2="116" stroke="{t["border"]}"/>')
    label(s, 380, 214, 'Arrow and Parquet: any language with an Arrow library reads it, no glue code.')
    return s


def remote(t) -> Svg:
    s = Svg(760, 300, 'From your machine, catena reaches the cluster only through slurmrestd', t)
    s.title('From your machine, catena reaches the cluster only through slurmrestd')
    s.box(24, 72, 200, 104, 'Your machine', ['catena CLI or catena-app;', 'manifests and scripts;',
                                             'token in the keychain'], accent=True)
    s.box(272, 56, 464, 216, '', band=True)
    s.text(288, 80, 'Cluster', weight=600)
    s.box(288, 96, 136, 64, 'slurmrestd', ['HTTPS, JWT'], center=True)
    s.box(448, 96, 120, 64, 'slurmctld', ['scheduler'], center=True)
    s.box(592, 96, 128, 64, 'compute nodes', ['jobs run', 'in work_dir'], center=True)
    s.box(288, 192, 136, 64, 'login node', ['ssh only'], center=True)
    s.arrow('M224 112H286')
    label(s, 248, 92, 'HTTPS')
    label(s, 248, 106, '+ token')
    s.arrow('M424 128H446')
    s.arrow('M568 128H590')
    s.arrow('M224 160V224H286', dashed=True)
    label(s, 120, 228, 'or an ssh tunnel')
    s.arrow('M356 192V162', dashed=True)
    return s


def dependencies(t) -> Svg:
    s = Svg(760, 236, 'afterok waits for success; afterany runs whatever happened', t)
    s.title('afterok waits for success; afterany runs whatever happened')
    s.box(40, 72, 160, 64, 'extract', ['job 100'], center=True)
    s.box(300, 72, 160, 64, 'load', ['job 101'], center=True)
    s.box(560, 140, 160, 64, 'cleanup', ['job 102'], center=True, accent=True)
    s.arrow('M200 104H298')
    label(s, 249, 94, 'afterok')
    s.arrow('M120 136V172H558', dashed=True)
    label(s, 330, 164, 'afterany')
    s.arrow('M460 104H520V156H558', dashed=True)
    label(s, 532, 94, 'afterany')
    return s


def signin(t) -> Svg:
    s = Svg(760, 484, 'A team server checks every sign-in and submits as the real Slurm user', t)
    s.title('A team server checks every sign-in and submits as the real Slurm user')
    cols = {'U': 96, 'I': 288, 'S': 480, 'R': 672}
    names = {'U': 'catena-app', 'I': 'Identity provider', 'S': 'catena serve', 'R': 'slurmrestd'}
    for k, x in cols.items():
        s.box(x - 80, 56, 160, 44, names[k], center=True, accent=(k == 'S'))
        s.parts.append(f'<line x1="{x}" x2="{x}" y1="100" y2="464" stroke="{t["border"]}" '
                       f'stroke-dasharray="4 3"/>')
    steps = [('U', 'I', 'sign in (code + PKCE)', False), ('I', 'U', 'access token', True),
             ('U', 'S', 'POST /runs, Bearer token', False), ('S', 'I', 'signing keys (cached)', False),
             ('S', 'S', 'validate: alice is Slurm user asmith', False),
             ('S', 'R', 'check account asmith exists', False),
             ('S', 'R', 'submit jobs as asmith', False), ('S', 'U', 'run, owned by alice', True)]
    y = 136
    for a, b, text, back in steps:
        if a == b:
            x = cols[a]
            s.arrow(f'M{x} {y - 6}H{x + 36}V{y + 14}H{x + 2}')
            label(s, x + 44, y + 8, text, anchor='start')
        else:
            x1, x2 = cols[a], cols[b]
            d = 1 if x2 > x1 else -1
            s.arrow(f'M{x1 + 4 * d} {y}H{x2 - 6 * d}', dashed=back)
            label(s, (x1 + x2) / 2, y - 8, text)
        y += 42
    return s


def test_cluster(t) -> Svg:
    s = Svg(760, 296, 'The test cluster is one container: a full Slurm with slurmrestd', t)
    s.title('The test cluster is one container: a full Slurm with slurmrestd')
    s.box(24, 196, 160, 64, 'repo on the host', ['mounted at /data'], center=True)
    s.box(208, 56, 528, 220, '', band=True)
    s.text(224, 80, 'catena-slurm container', weight=600)
    s.box(224, 196, 152, 64, 'catena CLI', ["user 'catena'"], center=True, accent=True)
    s.box(224, 96, 152, 64, 'slurmrestd', [':6820, JWT'], center=True)
    s.box(400, 96, 136, 64, 'slurmctld', ['scheduler'], center=True)
    s.box(560, 96, 160, 64, 'slurmd', ["node 'slurm'"], center=True)
    s.box(560, 196, 160, 64, 'job output', ['~/lux/<run>/...'], center=True)
    s.arrow('M184 228H222')
    s.arrow('M300 196V162')
    label(s, 308, 184, 'HTTP', anchor='start')
    s.arrow('M376 128H398')
    s.arrow('M536 128H558')
    s.arrow('M640 160V194')
    return s


def internals(t) -> Svg:
    steps = [('catena run manifest.yml', '__main__.py'),
             ('Manifest.load()', 'YAML → JobManifest → definitions; --only / --from-run'),
             ('TaskDAG', 'validate references, outputs and cycles'),
             ('Manifest.build_jobs()', 'one SlurmJob per job that runs; reused jobs left out'),
             ('JobScript and lux.wrap_script', 'render the script; add the driver (modules, retries, Lux)'),
             ('Jobs.submit()', 'topological order'),
             ('SlurmJob.submit()', '--dependency from parent ids; POST job/submit'),
             ('Manifest.save_run()', 'run store: ~/.catena/catena.db'),
             ('Run.refresh()', 'poll states; cancel and mark SKIPPED after a failed parent')]
    s = Svg(760, 92 + 64 * len(steps), 'What happens between `catena run` and Slurm', t)
    s.title('What happens between `catena run` and Slurm')
    for i, (name, line) in enumerate(steps):
        y = 56 + 64 * i
        s.box(120, y, 520, 48, '', accent=(i == 0))
        s.text(140, y + 21, name, weight=600)
        s.text(140, y + 38, line, size=11.5, muted=True)
        if i < len(steps) - 1:
            s.arrow(f'M380 {y + 48}V{y + 62}')
    return s


def retry(t) -> Svg:
    s = Svg(760, 332, 'A retry runs what failed and everything after it; finished work is reused', t)
    s.title('A retry runs what failed and everything after it; finished work is reused')
    s.text(24, 92, 'run r1', weight=600)
    s.text(24, 228, 'catena retry r1', weight=600)
    label(s, 24, 246, 'new run r2', anchor='start')
    row1 = [('clean', '✓ COMPLETED', False), ('stats', '× FAILED', False),
            ('report', '– SKIPPED', False)]
    row2 = [('clean', '↺ REUSED from r1', False), ('stats', '✓ COMPLETED', True),
            ('report', '✓ COMPLETED', True)]
    for row, y in ((row1, 64), (row2, 200)):
        for i, (name, state, acc) in enumerate(row):
            x = 176 + 196 * i
            s.box(x, y, 168, 64, name, [state], center=True, accent=acc, dashed=(row is row2 and i == 0))
            if i < 2:
                s.arrow(f'M{x + 168} {y + 32}H{x + 194}')
    s.arrow('M260 128V198', dashed=True)
    label(s, 268, 164, "outputs read in place from r1's folder; nothing copied", anchor='start')
    label(s, 380, 312, 'Fix the script, then retry: only stats and report are submitted to Slurm.')
    return s


def array(t) -> Svg:
    s = Svg(760, 352, 'A sweep is one job array: each task gets its parameters and writes its part', t)
    s.title('A sweep is one job array: each task gets its parameters and writes its part')
    s.box(24, 116, 176, 112, 'sweep', ['array:', '  lr: [0.1, 0.01]', '  layers: [2, 4]',
                                        'array_parallel: 2'], accent=True)
    params = ['lr=0.1 layers=2', 'lr=0.1 layers=4', 'lr=0.01 layers=2', 'lr=0.01 layers=4']
    for i, p in enumerate(params):
        y = 60 + 58 * i
        s.box(240, y, 176, 46, f'task {i}', [p], center=True)
        s.arrow(f'M200 172C220 172 220 {y + 23} 238 {y + 23}')
        s.arrow(f'M416 {y + 23}H446')
    s.box(448, 60, 152, 220, '', band=True)
    s.text(464, 84, 'scores/', weight=600)
    for i in range(4):
        s.text(464, 108 + 22 * i, f'task-{i}/  sealed', size=11.5, muted=True)
    s.text(464, 214, '_lux.json', size=11.5, weight=600)
    s.text(464, 230, 'sealed by the last', size=11.5, muted=True)
    s.text(464, 246, 'task to finish', size=11.5, muted=True)
    s.box(632, 136, 104, 64, 'best', ['reads 4 rows'], center=True)
    s.arrow('M600 168H630')
    label(s, 380, 322, 'afterok on an array waits for every task; one failed task fails the array '
                       'and nothing reads a partial output.')
    return s


def local(t) -> Svg:
    s = Svg(760, 300, 'With --cluster local, the same job driver runs on your machine', t)
    s.title('With --cluster local, the same job driver runs on your machine')
    s.box(24, 76, 712, 140, '', band=True)
    s.text(40, 100, 'this machine', weight=600)
    s.box(40, 116, 152, 80, 'catena run', ['--cluster local'], center=True, accent=True)
    s.box(224, 116, 168, 80, 'supervisor', ['one per job, detached;', 'waits for afterok'],
          center=True)
    s.box(424, 116, 152, 80, 'job driver', ['modules, container,', 'retries, Lux sealing'],
          center=True)
    s.box(608, 116, 112, 80, 'your script', ['any language'], center=True)
    s.arrow('M192 156H222')
    s.arrow('M392 156H422')
    s.arrow('M576 156H606')
    s.box(224, 236, 352, 48, '', dashed=True)
    s.text(400, 256, 'state, times, exit code, CPU and memory', size=11.5, anchor='middle')
    s.text(400, 272, 'read by status, show, monitor and catena serve', size=11.5, muted=True,
           anchor='middle')
    s.arrow('M308 196V234', dashed=True)
    return s


DIAGRAMS: Dict[str, Callable[[Dict[str, str]], Svg]] = {
    'system': system, 'identity': identity, 'app': app, 'pipeline': pipeline,
    'lux-handoff': lux_handoff, 'remote': remote, 'dependencies': dependencies,
    'signin': signin, 'test-cluster': test_cluster, 'internals': internals, 'retry': retry,
    'array': array, 'local': local}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, draw in DIAGRAMS.items():
        for theme, t in THEMES.items():
            path = OUT / f'{name}-{theme}.svg'
            path.write_text(draw(t).render())
            print(path.relative_to(OUT.parents[2]))


if __name__ == '__main__':
    main()
