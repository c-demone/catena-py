# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The catena design system for the terminal: colour tokens, state glyphs and
formats, shared by `catena monitor` (Textual themes) and anything else that
draws state on a terminal. Values come from the Catena Design System
(tokens.json); keep them in step with it.
"""
from __future__ import annotations

from typing import Dict, Optional

# colour tokens, per theme
TOKENS: Dict[str, Dict[str, str]] = {
    'dark': {
        'ground': '#0a0c10', 'canvas': '#06080b', 'surface': '#10141b',
        'text': '#e6eaf0', 'text-muted': '#8a9aab', 'border': '#1e2530',
        'header': '#0f1622', 'navy': '#3b6496', 'cyan': '#18c3ef', 'cyan-text': '#4fd3f5',
        'state-pending': '#f2b84b', 'state-running': '#18c3ef', 'state-completed': '#5ccb8a',
        'state-failed': '#f2777a', 'state-cancelled': '#d58ad9', 'state-skipped': '#7d8896',
    },
    'light': {
        'ground': '#f7f8fa', 'canvas': '#eef1f5', 'surface': '#ffffff',
        'text': '#0f1622', 'text-muted': '#4e5d6e', 'border': '#d0d8e4',
        'header': '#213c5e', 'navy': '#213c5e', 'cyan': '#18c3ef', 'cyan-text': '#0a7396',
        'state-pending': '#8f5d00', 'state-running': '#0a7396', 'state-completed': '#1e7a45',
        'state-failed': '#c42b32', 'state-cancelled': '#9a3fa0', 'state-skipped': '#5f6b78',
    },
}

# job state -> (token, glyph); the glyph always goes with the colour
_STATES = {
    'PENDING': ('state-pending', '○'), 'CONFIGURING': ('state-pending', '○'),
    'RUNNING': ('state-running', '◐'), 'COMPLETING': ('state-running', '◐'),
    'COMPLETED': ('state-completed', '✓'),
    'REUSED': ('state-completed', '↺'),          # outputs taken from an earlier run
    'FAILED': ('state-failed', '×'), 'TIMEOUT': ('state-failed', '×'),
    'OUT_OF_MEMORY': ('state-failed', '×'), 'NODE_FAIL': ('state-failed', '×'),
    'BOOT_FAIL': ('state-failed', '×'), 'DEADLINE': ('state-failed', '×'),
    'PREEMPTED': ('state-failed', '×'),
    'CANCELLED': ('state-cancelled', '⊘'),
    'SKIPPED': ('state-skipped', '–'),
}

# run summary order: '3 completed · 1 running · 1 pending'
SUMMARY_ORDER = ['state-completed', 'state-running', 'state-pending', 'state-failed',
                 'state-cancelled', 'state-skipped']
SUMMARY_WORD = {'state-completed': 'completed', 'state-running': 'running',
                'state-pending': 'pending', 'state-failed': 'failed',
                'state-cancelled': 'cancelled', 'state-skipped': 'skipped'}


def state_token(state: Optional[str]) -> str:
    return _STATES.get((state or '').upper(), ('state-pending', '○'))[0]


def glyph(state: Optional[str]) -> str:
    return _STATES.get((state or '').upper(), ('state-pending', '○'))[1]


def color(state: Optional[str], theme: str = 'dark') -> str:
    return TOKENS[theme][state_token(state)]


def duration(seconds: Optional[float]) -> str:
    """Design-system durations: '42s', '3m 07s', '1h 04m 12s'."""
    if seconds is None:
        return '—'
    s = int(round(seconds))
    if s < 60:
        return f'{s}s'
    if s < 3600:
        return f'{s // 60}m {s % 60:02d}s'
    return f'{s // 3600}h {(s % 3600) // 60:02d}m {s % 60:02d}s'


def textual_themes():
    """The two Textual themes, built from the tokens."""
    from textual.theme import Theme
    out = []
    for name, t in TOKENS.items():
        out.append(Theme(
            name=f'catena-{name}', dark=(name == 'dark'),
            primary=t['navy'], secondary=t['cyan'], accent=t['cyan'],
            foreground=t['text'], background=t['ground'], surface=t['surface'],
            panel=t['header'], boost=t['canvas'],
            success=t['state-completed'], warning=t['state-pending'], error=t['state-failed'],
            variables={
                'text-muted': t['text-muted'], 'border': t['border'],
                # header and footer sit on the dark header colour in both themes
                'footer-background': t['header'], 'footer-foreground': TOKENS['dark']['text'],
                'footer-description-foreground': TOKENS['dark']['text'],
                'footer-key-foreground': TOKENS['dark']['cyan-text'],
                'footer-key-background': t['header'],
                'block-cursor-background': t['navy'], 'block-cursor-foreground': '#e6eaf0',
                'block-cursor-text-style': 'bold',
                'input-selection-background': f"{t['cyan']} 35%",
                'scrollbar': t['border'], 'scrollbar-hover': t['navy'],
            }))
    return out
