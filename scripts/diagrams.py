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


DIAGRAMS: Dict[str, Callable[[Dict[str, str]], Svg]] = {
    'system': system, 'identity': identity, 'app': app}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, draw in DIAGRAMS.items():
        for theme, t in THEMES.items():
            path = OUT / f'{name}-{theme}.svg'
            path.write_text(draw(t).render())
            print(path.relative_to(OUT.parents[2]))


if __name__ == '__main__':
    main()
