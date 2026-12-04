# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
btop-style charts for the terminal: braille area graphs (2 samples and 4 levels
per character) and level bars, coloured on a gradient from the design system's
running cyan through pending amber to failed red as usage climbs.
"""
from __future__ import annotations

from typing import List, Optional, Sequence

from rich.text import Text

from . import theme as ds

# braille dots per column, bottom to top
_LEFT = (0x40, 0x04, 0x02, 0x01)
_RIGHT = (0x80, 0x20, 0x10, 0x08)


def level_token(fraction: float) -> str:
    """Gradient: calm under 60%, warm to 85%, hot above."""
    if fraction < 0.6:
        return 'state-running'
    if fraction < 0.85:
        return 'state-pending'
    return 'state-failed'


def braille_graph(values: Sequence[Optional[float]], width: int, height: int = 2,
                  mode: str = 'dark') -> List[Text]:
    """
    Area graph of the most recent values (each 0..1, None = no sample), newest
    on the right, `width` characters wide and `height` rows tall. Returns one
    Text per row, top first.
    """
    width, height = max(1, width), max(1, height)
    samples = [v for v in values][-width * 2:]
    samples = [None] * (width * 2 - len(samples)) + samples
    levels = height * 4
    rows: List[Text] = []
    for r in range(height):
        from_bottom = height - 1 - r
        style = ds.TOKENS[mode][level_token((from_bottom + 0.5) / height)]
        chars = []
        for c in range(width):
            code = 0x2800
            for side, dots in ((samples[2 * c], _LEFT), (samples[2 * c + 1], _RIGHT)):
                if side is None:
                    continue
                filled = round(max(0.0, min(1.0, side)) * levels) - from_bottom * 4
                for i in range(max(0, min(4, filled))):
                    code |= dots[i]
            chars.append(chr(code))
        rows.append(Text(''.join(chars), style=style))
    return rows


def bar(fraction: Optional[float], width: int, mode: str = 'dark') -> Text:
    """▕█████░░░░▏ in the level colour; dim when unknown."""
    width = max(1, width)
    t = Text('▕', style=ds.TOKENS[mode]['text-muted'])
    if fraction is None:
        t.append('·' * width, style=ds.TOKENS[mode]['text-muted'])
    else:
        f = max(0.0, min(1.0, fraction))
        full = round(f * width)
        t.append('█' * full, style=ds.TOKENS[mode][level_token(f)])
        t.append('░' * (width - full), style=ds.TOKENS[mode]['border'])
    t.append('▏', style=ds.TOKENS[mode]['text-muted'])
    return t


def size_mb(mb: Optional[float]) -> str:
    if mb is None:
        return '—'
    return f'{mb / 1024:.1f} GB' if mb >= 1024 else f'{mb:.0f} MB'
