# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The run's DAG on a terminal: one box per job, laid out in layers from left to
right, with edges between them.

    ╭──────────────────╮      ╭──────────────────╮
    │ ✓ clean          │──╮──▶│ ⠹ train          │
    │   #4812 · 42s    │  │   │   #4813 · 12m 07s│
    ╰──────────────────╯  │   ╰──────────────────╯

Box borders take the job's state colour; a running job shows a cyan braille
spinner instead of its glyph. afterok edges are solid, the other dependency
kinds dashed; edges into a running job are cyan.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from rich.text import Text
from textual.binding import Binding
from textual.message import Message
from textual.widget import Widget

from . import theme as ds

BOX_W, BOX_H = 22, 4
GAP_X, GAP_Y = 8, 1
SPINNER = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
RUNNING = {'RUNNING', 'COMPLETING'}


@dataclass
class Box:
    name: str
    layer: int
    row: int
    x: int = 0
    y: int = 0
    dummy: bool = False          # a point an edge passes through, not a job


def layout(jobs: List[dict]) -> Tuple[Dict[str, Box], List[Tuple[str, str, str]]]:
    """
    Layers by longest path from the first jobs. An edge that spans several
    layers passes through a placeholder in each layer it crosses (so it never
    runs through a box). Rows are ordered by the average row of each node's
    predecessors, which keeps crossings down. `jobs`: [{'name', 'parents':
    {kind: [names]}}] in manifest order. Returns boxes (jobs and placeholders)
    and edges between adjacent layers as (from, to, kind).
    """
    names = [j['name'] for j in jobs]
    parents: Dict[str, List[Tuple[str, str]]] = {n: [] for n in names}
    for j in jobs:
        for kind, ps in (j.get('parents') or {}).items():
            for p in ps:
                if p in parents and p != j['name'] and p not in [q for q, _ in parents[j['name']]]:
                    parents[j['name']].append((p, kind))
    layer: Dict[str, int] = {}

    def depth(n, seen=()):
        if n in layer:
            return layer[n]
        if n in seen:                      # a cycle can't be submitted; don't loop
            return 0
        layer[n] = 1 + max((depth(p, seen + (n,)) for p, _ in parents[n]), default=-1)
        return layer[n]

    for n in names:
        depth(n)

    # split long edges into one-layer segments through placeholders
    nodes_in: Dict[int, List[str]] = {}
    for n in names:
        nodes_in.setdefault(layer[n], []).append(n)
    preds: Dict[str, List[str]] = {n: [] for n in names}
    edges: List[Tuple[str, str, str]] = []
    dummy_layer: Dict[str, int] = {}
    for n in names:
        for p, kind in parents[n]:
            prev = p
            for L in range(layer[p] + 1, layer[n]):
                d = f'\0{p}>{n}@{L}'
                dummy_layer[d] = L
                nodes_in.setdefault(L, []).append(d)
                preds[d] = [prev]
                edges.append((prev, d, kind))
                prev = d
            preds[n].append(prev)
            edges.append((prev, n, kind))

    boxes: Dict[str, Box] = {}
    order = {n: i for i, n in enumerate(names)}
    for L in sorted(nodes_in):
        members = nodes_in[L]
        if L:
            def bary(n):
                rows = [boxes[p].row for p in preds.get(n, []) if p in boxes]
                return sum(rows) / len(rows) if rows else 0
            # jobs first, the points long edges pass through below them
            members.sort(key=lambda n: (n in dummy_layer, bary(n), order.get(n, len(order))))
        next_row = 0
        for n in members:
            row = next_row
            if n in dummy_layer:
                # a long edge keeps the row it had in the previous layer, so it
                # runs straight along the bottom instead of weaving between boxes
                pred = boxes.get(preds[n][0]) if preds.get(n) else None
                if pred is not None and pred.dummy:
                    row = max(next_row, pred.row)
            boxes[n] = Box(n, L, row, x=L * (BOX_W + GAP_X), y=row * (BOX_H + GAP_Y),
                           dummy=n in dummy_layer)
            next_row = row + 1
    return boxes, edges


# line characters as the directions they connect, so crossing edges merge into junctions
_DIRS = {'─': 'EW', '╌': 'EW', '│': 'NS', '┆': 'NS', '╮': 'SW', '╯': 'NW', '╰': 'NE',
         '╭': 'ES', '┬': 'ESW', '┴': 'ENW', '├': 'ENS', '┤': 'NSW', '┼': 'ENSW'}
_JOIN = {'EW': '─', 'NS': '│', 'SW': '╮', 'NW': '╯', 'NE': '╰', 'ES': '╭', 'ESW': '┬',
         'ENW': '┴', 'ENS': '├', 'NSW': '┤', 'ENSW': '┼'}


class Canvas:
    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.cells = [[(' ', '') for _ in range(width)] for _ in range(height)]

    def put(self, x: int, y: int, ch: str, style: str = '', merge: bool = False) -> None:
        if not (0 <= x < self.w and 0 <= y < self.h):
            return
        old, old_style = self.cells[y][x]
        if merge and old in _DIRS and ch in _DIRS and old != ch:
            joined = ''.join(sorted(set(_DIRS[old]) | set(_DIRS[ch])))
            ch = _JOIN.get(joined, ch)
            # a junction with a live (cyan) edge stays cyan
            style = style if style != old_style and 'cyan' in (style or '') else (style or old_style)
        self.cells[y][x] = (ch, style)

    def put_line(self, x: int, y: int, ch: str, style: str = '') -> None:
        self.put(x, y, ch, style, merge=True)

    def text(self, x: int, y: int, s: str, style: str = '') -> None:
        for i, ch in enumerate(s):
            self.put(x + i, y, ch, style)

    def render(self) -> Text:
        out = Text()
        for y, row in enumerate(self.cells):
            for ch, style in row:
                out.append(ch, style=style or None)
            if y < self.h - 1:
                out.append('\n')
        return out


def draw(jobs: List[dict], mode: str = 'dark', selected: Optional[str] = None,
         now: Optional[float] = None) -> Text:
    """
    The whole DAG as Text. `jobs`: [{'name', 'parents', 'state', 'jobid',
    'elapsed'}] (elapsed in seconds or None).
    """
    t = ds.TOKENS[mode]
    boxes, edges = layout(jobs)
    if not boxes:
        return Text('no jobs', style=t['text-muted'])
    by_name = {j['name']: j for j in jobs}
    width = max(b.x for b in boxes.values()) + BOX_W + 1
    height = max(b.y for b in boxes.values()) + BOX_H
    c = Canvas(width, height)

    # edges first, then boxes
    def target_job(n):                      # the real job an edge segment leads to
        return n.split('>', 1)[1].rsplit('@', 1)[0] if n.startswith('\0') else n

    for src, dst, kind in edges:
        p, q = boxes[src], boxes[dst]
        running = (by_name[target_job(dst)].get('state') or '') in RUNNING
        style = t['cyan'] if running else t['navy']
        h_ch, v_ch = ('─', '│') if kind in ('afterok', 'data') else ('╌', '┆')
        x0 = p.x + (BOX_W if not p.dummy else BOX_W)
        y0, y1 = p.y + 1, q.y + 1
        if p.dummy:                         # the edge runs straight through a placeholder
            for x in range(p.x, p.x + BOX_W):
                c.put_line(x, y0, h_ch, style)
        x1 = q.x - 1
        mid = x0 + (GAP_X - 2) // 2
        for x in range(x0, mid):
            c.put_line(x, y0, h_ch, style)
        if y1 == y0:
            c.put_line(mid, y0, h_ch, style)
        else:
            c.put_line(mid, y0, '╮' if y1 > y0 else '╯', style)
            for y in range(min(y0, y1) + 1, max(y0, y1)):
                c.put_line(mid, y, v_ch, style)
            c.put_line(mid, y1, '╰' if y1 > y0 else '╭', style)
        for x in range(mid + 1, x1 + (1 if q.dummy else 0)):
            c.put_line(x, y1, h_ch, style)
        if not q.dummy:
            c.put_line(x1, y1, '▶', style)

    frame = SPINNER[int((now or time.time()) * 10) % len(SPINNER)]
    for name, b in boxes.items():
        if b.dummy:
            continue
        j = by_name[name]
        state = j.get('state')
        color = ds.color(state, mode) if state else t['text-muted']
        sel = name == selected
        tl, tr, bl, br, hz, vt = ('┏', '┓', '┗', '┛', '━', '┃') if sel else \
            ('╭', '╮', '╰', '╯', '─', '│')
        bstyle = f'bold {color}' if sel else color
        c.text(b.x, b.y, tl + hz * (BOX_W - 2) + tr, bstyle)
        for dy in (1, 2):
            c.put(b.x, b.y + dy, vt, bstyle)
            c.text(b.x + 1, b.y + dy, ' ' * (BOX_W - 2))
            c.put(b.x + BOX_W - 1, b.y + dy, vt, bstyle)
        c.text(b.x, b.y + 3, bl + hz * (BOX_W - 2) + br, bstyle)
        running = (state or '') in RUNNING
        mark = frame if running else (ds.glyph(state) if state else '·')
        c.put(b.x + 2, b.y + 1, mark, t['cyan'] if running else color)
        label = name if len(name) <= BOX_W - 6 else name[:BOX_W - 7] + '…'
        c.text(b.x + 4, b.y + 1, label, f"bold {t['text']}" if sel else 'bold')
        sub = f"#{j['jobid']}" if j.get('jobid') else 'not submitted'
        if j.get('tasks'):                       # a job array: tasks done
            sub = f"{j['tasks'][0]}/{j['tasks'][1]} tasks"
        if j.get('elapsed') is not None:
            sub += f" · {ds.duration(j['elapsed'])}"
        c.text(b.x + 4, b.y + 2, sub[:BOX_W - 6], t['text-muted'])
    return c.render()


class DagView(Widget, can_focus=True):
    """Focusable DAG; arrows move between boxes, Enter opens the job."""

    BINDINGS = [
        Binding('left', 'move(-1, 0)', show=False), Binding('right', 'move(1, 0)', show=False),
        Binding('up', 'move(0, -1)', show=False), Binding('down', 'move(0, 1)', show=False),
        Binding('enter', 'open', 'Job details'),
    ]
    DEFAULT_CSS = "DagView { width: auto; height: auto; padding: 1 2; }"

    class Selected(Message):
        def __init__(self, name: str, open: bool = False):
            super().__init__()
            self.name, self.open = name, open

    def __init__(self, **kw):
        super().__init__(**kw)
        self.jobs: List[dict] = []
        self.mode = 'dark'
        self.selected: Optional[str] = None

    def set_jobs(self, jobs: List[dict], mode: str, selected: Optional[str]) -> None:
        self.jobs, self.mode, self.selected = jobs, mode, selected
        boxes, _ = layout(jobs)
        if boxes:
            self.styles.width = max(b.x for b in boxes.values()) + BOX_W + 5
            self.styles.height = max(b.y for b in boxes.values()) + BOX_H + 2
        self.refresh()

    @property
    def animating(self) -> bool:
        return any((j.get('state') or '') in RUNNING for j in self.jobs)

    def render(self) -> Text:
        return draw(self.jobs, self.mode, self.selected)

    def action_move(self, dx: int, dy: int) -> None:
        boxes = {n: b for n, b in layout(self.jobs)[0].items() if not b.dummy}
        if not boxes:
            return
        cur = boxes.get(self.selected) or next(iter(boxes.values()))
        if dy:
            same = sorted((b for b in boxes.values() if b.layer == cur.layer), key=lambda b: b.row)
            idx = max(0, min(len(same) - 1, [b.name for b in same].index(cur.name) + dy))
            target = same[idx]
        else:
            layers = [b for b in boxes.values() if b.layer == cur.layer + dx]
            if not layers:
                return
            target = min(layers, key=lambda b: abs(b.row - cur.row))
        self.selected = target.name
        self.refresh()
        self.post_message(self.Selected(target.name))
        self.scroll_to_region_of(target)

    def scroll_to_region_of(self, box: Box) -> None:
        from textual.geometry import Region
        try:
            self.scroll_to_region(Region(box.x, box.y, BOX_W + 4, BOX_H + 2), animate=False)
        except Exception:
            pass

    def action_open(self) -> None:
        if self.selected:
            self.post_message(self.Selected(self.selected, open=True))
