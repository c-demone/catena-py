# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
catena monitor: one run, live. Jobs with their states and a timeline, and for
the selected job its details, logs and events.

    ┌ ◆ catena · run 20261204-… · ✓ 2 completed · ◐ 1 running ──────────┐
    │ job      state        node  queued  ran     exit  cpu  peak mem  │
    │ clean    ✓ COMPLETED  n1    1s      12s     0     9s   210 MB ██ │
    │ stats    ◐ RUNNING    n2    3s      4s                       ██ │
    ├ Details │ Logs │ Events ─────────────────────────────────────────┤
    │ …                                                                │
    └ r refresh · e stdout/stderr · c cancel · t theme · q quit ───────┘

Everything comes from catena.runs.Run (the run store), refreshed from the
cluster every few seconds in a worker thread. Colours, glyphs and durations
follow the Catena Design System (catena.tui.theme).
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import (DataTable, Footer, Label, Log, Static, TabbedContent,
                             TabPane, Button)
from textual.containers import Horizontal

from ..executors import FINAL_STATES
from ..runs import Run
from . import theme as ds

BAR_WIDTH = 24


class Confirm(ModalScreen[bool]):
    """Yes/no before cancelling a run."""

    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 56; height: auto; padding: 1 2; background: $surface;
                         border: round $error; }
    Confirm Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    Confirm Button { margin-left: 2; }
    """

    def __init__(self, question: str):
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.question)
            with Horizontal():
                yield Button('Keep running', id='no')
                yield Button('Cancel run', id='yes', variant='error')

    @on(Button.Pressed)
    def answer(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == 'yes')


class MonitorApp(App):
    TITLE = 'catena monitor'
    CSS = """
    Screen { background: $background; }
    #header { height: 1; padding: 0 1; background: $panel; color: $foreground; }
    #jobs { height: 1fr; min-height: 6; background: $surface; border: round $border;
            border-title-color: $text-muted; }
    #jobs > .datatable--header { background: $surface; color: $text-muted; text-style: bold; }
    TabbedContent { height: 1fr; min-height: 8; }
    #details { padding: 0 1; background: $surface; height: auto; }
    Log { background: #0a0c10; color: #e6eaf0; }
    #events { background: $surface; }
    #status { height: 1; padding: 0 1; color: $text-muted; }
    """
    BINDINGS = [
        Binding('r', 'refresh', 'Refresh'),
        Binding('e', 'toggle_stream', 'stdout/stderr'),
        Binding('c', 'cancel_run', 'Cancel run'),
        Binding('t', 'toggle_theme', 'Theme'),
        Binding('d', "show_tab('details')", 'Details', show=False),
        Binding('l', "show_tab('logs')", 'Logs', show=False),
        Binding('v', "show_tab('events')", 'Events', show=False),
        Binding('q', 'quit', 'Quit'),
    ]

    def __init__(self, run: Run, poll: float = 5.0, refresh_on_start: bool = True):
        super().__init__()
        self.run_obj = run
        self.poll = poll
        self.refresh_on_start = refresh_on_start
        self.selected: Optional[str] = run.jobs[0].name if run.jobs else None
        self.stream = 'out'
        self.mode = 'dark'
        self._log_sent: Dict[tuple, int] = {}
        self.last_error: Optional[str] = None

    # ---------- layout ----------

    def compose(self) -> ComposeResult:
        yield Static(id='header')
        table = DataTable(id='jobs', cursor_type='row', zebra_stripes=False)
        table.border_title = 'jobs'
        yield table
        with TabbedContent(initial='details-tab'):
            with TabPane('Details', id='details-tab'):
                yield Static(id='details')
            with TabPane('Logs', id='logs-tab'):
                yield Log(id='log', highlight=False, auto_scroll=True)
            with TabPane('Events', id='events-tab'):
                yield DataTable(id='events', cursor_type='row', show_cursor=False)
        yield Static(id='status')
        yield Footer()

    def on_mount(self) -> None:
        for t in ds.textual_themes():
            self.register_theme(t)
        self.theme = 'catena-dark'
        jobs = self.query_one('#jobs', DataTable)
        for label, key in [('job', 'job'), ('state', 'state'), ('node', 'node'),
                           ('queued', 'queued'), ('ran', 'ran'), ('exit', 'exit'),
                           ('cpu', 'cpu'), ('peak mem', 'mem'), ('timeline', 'bar')]:
            jobs.add_column(label, key=key)
        events = self.query_one('#events', DataTable)
        for label in ('time', 'job', 'event', 'from', 'details'):
            events.add_column(label, key=label)
        self.render_all()
        if self.refresh_on_start:
            self.refresh_run()
        self.set_interval(self.poll, self.refresh_run)

    # ---------- data ----------

    @work(thread=True, exclusive=True, group='refresh')
    def refresh_run(self) -> None:
        """Ask the cluster (off the UI thread), then redraw."""
        try:
            if not self.run_obj.done:
                self.run_obj.refresh()
            else:
                self.run_obj.reload()
            self.last_error = None
        except Exception as e:                       # keep showing what's stored
            self.last_error = str(e)
        self.call_from_thread(self.render_all)

    def tok(self, name: str) -> str:
        return ds.TOKENS[self.mode][name]

    def state_text(self, state: Optional[str]) -> Text:
        return Text(f'{ds.glyph(state)} {state or "—"}', style=ds.color(state, self.mode))

    def render_all(self) -> None:
        self.render_header()
        self.render_jobs()
        self.render_details()
        self.render_events()
        self.render_logs()
        status = f'updated {time.strftime("%H:%M:%S")} · every {self.poll:g}s'
        if self.last_error:
            status += f' · could not reach the cluster: {self.last_error}'
        self.query_one('#status', Static).update(Text(status, style=self.tok('text-muted')))

    def render_header(self) -> None:
        run = self.run_obj
        head = Text()
        head.append('◆ ', style=self.tok('cyan'))
        head.append('catena', style='bold')
        head.append(f' · run ', style=self.tok('text-muted'))
        head.append(run.run_id, style='bold')
        head.append(f" · {run.record.get('cluster_profile') or ''}"
                    f"{' (remote)' if run.record.get('remote') else ''} · ",
                    style=self.tok('text-muted'))
        counts: Dict[str, int] = {}
        for j in run.jobs:
            t = ds.state_token(j.state)
            counts[t] = counts.get(t, 0) + 1
        parts = [(t, counts[t]) for t in ds.SUMMARY_ORDER if counts.get(t)]
        for i, (t, n) in enumerate(parts):
            if i:
                head.append(' · ', style=self.tok('text-muted'))
            g = {'state-completed': '✓', 'state-running': '◐', 'state-pending': '○',
                 'state-failed': '×', 'state-cancelled': '⊘', 'state-skipped': '–'}[t]
            head.append(f'{g} {n} {ds.SUMMARY_WORD[t]}', style=self.tok(t))
        if run.done:
            head.append(f'   {run.status}', style=f"bold {ds.color(run.status, self.mode)}")
        self.query_one('#header', Static).update(head)

    def render_jobs(self) -> None:
        table = self.query_one('#jobs', DataTable)
        rows = self.run_obj.timeline()
        starts = [r['submitted'] for r in rows if r['submitted']]
        ends = [r['ended'] or time.time() for r in rows if r['started']]
        t0, t1 = (min(starts), max(ends)) if starts and ends else (None, None)
        cursor = table.cursor_row
        table.clear()
        for r in rows:
            table.add_row(
                Text(r['job'], style='bold'), self.state_text(r['state']),
                r['nodes'] or '—', ds.duration(r['queued_seconds']),
                ds.duration(r['run_seconds']),
                '—' if r['exit_code'] is None else str(r['exit_code']),
                ds.duration(r['cpu_seconds']),
                f"{r['peak_memory_mb']:.0f} MB" if r['peak_memory_mb'] else '—',
                self.bar(r, t0, t1), key=r['job'])
        if rows:
            table.move_cursor(row=min(max(cursor, 0), len(rows) - 1))

    def bar(self, r, t0, t1) -> Text:
        """A job's place on the run's timeline: dotted while it waits, solid while it runs."""
        out = Text()
        if not (t0 and t1 and t1 > t0 and r['submitted']):
            return out
        scale = BAR_WIDTH / (t1 - t0)
        sub = int((r['submitted'] - t0) * scale)
        start = int(((r['started'] or time.time()) - t0) * scale)
        end = int(((r['ended'] or time.time()) - t0) * scale) if r['started'] else start
        start, end = min(start, BAR_WIDTH - 1), min(max(end, start + 1), BAR_WIDTH)
        out.append(' ' * sub)
        out.append('·' * max(start - sub, 0), style=self.tok('text-muted'))
        if r['started']:
            out.append('█' * (end - start), style=ds.color(r['state'], self.mode))
        return out

    def render_details(self) -> None:
        if self.selected is None:
            return
        try:
            j = self.run_obj.job(self.selected)
        except KeyError:
            return
        d = j.stored_details()
        muted = self.tok('text-muted')
        t = Text()

        def row(key, value, style=''):
            t.append(f'{key:<14}', style=muted)
            t.append(f'{value}\n', style=style)

        row('job', j.name, 'bold')
        t.append(f'{"state":<14}', style=muted)
        t.append_text(self.state_text(j.state))
        t.append('\n')
        row('slurm id', j.jobid or '—')
        deps = ', '.join(f'{p} ({k})' for k, ps in j.depends_on.items() for p in ps)
        row('after', deps or '—')
        if d:
            fmt = lambda ts: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)) if ts else '—'
            row('node', d.nodes or '—')
            row('partition', d.partition or '—')
            row('submitted', fmt(d.submit_time))
            row('started', fmt(d.start_time))
            row('ended', fmt(d.end_time))
            row('exit code', '—' if d.exit_code is None else d.exit_code,
                self.tok('state-failed') if d.exit_code else '')
            if d.reason:
                row('reason', d.reason, self.tok('state-failed'))
            row('requested', f"{d.cpus or '—'} cpu · {d.memory_mb or '—'} MB · "
                             f"{d.time_limit_minutes or '—'} min")
            if d.usage:
                mem = f'{d.usage.peak_memory_mb:.0f} MB' if d.usage.peak_memory_mb else '—'
                row('used', f'{ds.duration(d.usage.cpu_seconds)} cpu · {mem} peak')
            row('stdout', d.stdout or j.log_path('out') or '—', self.tok('cyan-text'))
            row('stderr', d.stderr or j.log_path('err') or '—', self.tok('cyan-text'))
        outs = j.row.get('outputs') or []
        if outs:
            row('outputs', ', '.join(outs))
        ins = j.row.get('inputs') or {}
        if ins:
            row('inputs', ', '.join(f'{k} ← {v}' for k, v in ins.items()))
        self.query_one('#details', Static).update(t)

    def render_events(self) -> None:
        table = self.query_one('#events', DataTable)
        table.clear()
        muted = self.tok('text-muted')
        events = self.run_obj.events(self.selected) if self.selected else self.run_obj.events()
        for e in events:
            data = e['data'] or {}
            if e['kind'] == 'state_changed':
                detail = Text()
                detail.append_text(self.state_text(data.get('from')) if data.get('from') else Text('—', style=muted))
                detail.append(' → ', style=muted)
                detail.append_text(self.state_text(data.get('to')))
            else:
                detail = Text(', '.join(f'{k}={v}' for k, v in data.items() if v not in (None, '', [])))
            table.add_row(Text(time.strftime('%H:%M:%S', time.localtime(e['ts'])), style=muted),
                          e['job'] or 'run', e['kind'], Text(e['source'], style=muted), detail)

    def render_logs(self) -> None:
        if self.selected is None:
            return
        log = self.query_one('#log', Log)
        key = (self.selected, self.stream)
        try:
            text = self.run_obj.job(self.selected).logs(self.stream)
        except Exception as e:
            text = None
            if self._log_sent.get(key) != -1:
                log.clear()
                log.write_line(f'× {e}')
                self._log_sent[key] = -1
            return
        if text is None:
            if key not in self._log_sent:
                log.clear()
                log.write_line(f'no {self.stream} log yet')
                self._log_sent[key] = 0
            return
        sent = max(self._log_sent.get(key, 0), 0)
        if sent == 0:
            log.clear()
        if len(text) > sent:
            log.write(text[sent:])
            self._log_sent[key] = len(text)

    # ---------- interaction ----------

    @on(DataTable.RowHighlighted, '#jobs')
    def select_job(self, event: DataTable.RowHighlighted) -> None:
        name = event.row_key.value if event.row_key else None
        if name and name != self.selected:
            self.selected = name
            self._log_sent.pop((name, self.stream), None)
            self.query_one('#log', Log).clear()
            self.render_details()
            self.render_events()
            self.render_logs()

    def action_refresh(self) -> None:
        self.refresh_run()

    def action_toggle_stream(self) -> None:
        self.stream = 'err' if self.stream == 'out' else 'out'
        self._log_sent.pop((self.selected, self.stream), None)
        self.query_one('#log', Log).clear()
        self.query_one(TabbedContent).active = 'logs-tab'
        self.render_logs()
        self.notify(f'showing std{self.stream}', timeout=2)

    def action_toggle_theme(self) -> None:
        self.mode = 'light' if self.mode == 'dark' else 'dark'
        self.theme = f'catena-{self.mode}'
        self.render_all()

    def action_show_tab(self, tab: str) -> None:
        self.query_one(TabbedContent).active = f'{tab}-tab'

    def action_cancel_run(self) -> None:
        if self.run_obj.done:
            self.notify('this run has already finished', timeout=3)
            return

        def answer(yes: Optional[bool]) -> None:
            if yes:
                self.cancel_run()
        self.push_screen(Confirm(f'Cancel every unfinished job of run {self.run_obj.run_id}?'),
                         answer)

    @work(thread=True, group='cancel')
    def cancel_run(self) -> None:
        run = self.run_obj
        cancelled: List[str] = []
        for j in run.jobs:
            if j.jobid is not None and j.state not in FINAL_STATES:
                try:
                    run.executor.cancel(j.jobid)
                    run.store.record_state(run.run_id, j.name, 'CANCELLED')
                    cancelled.append(j.name)
                except Exception as e:
                    self.call_from_thread(self.notify, f'cancel {j.name}: {e}', severity='error')
        run.store.add_event(run.run_id, None, 'run_cancelled', {'jobs': cancelled})
        run.reload()
        if run.done:
            run.store.finish_run(run.run_id, 'CANCELLED')
            run.reload()
        self.call_from_thread(self.render_all)
        self.call_from_thread(self.notify, f'cancelled {len(cancelled)} job(s)', timeout=3)


def run_monitor(run_ref: str = 'latest', poll: float = 5.0) -> int:
    run = Run.load(run_ref)
    MonitorApp(run, poll=poll).run()
    return 0
