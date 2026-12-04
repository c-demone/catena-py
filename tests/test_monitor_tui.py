# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""catena monitor (Textual), run headless with Textual's pilot."""
import asyncio

import pytest

pytest.importorskip('textual')
from textual.widgets import DataTable, Log, Static, TabbedContent

from catena import Manifest
from catena.runs import Run
from catena.tui import MonitorApp
from catena.tui import theme as ds

from conftest import write_manifest
from test_pipeline import PIPELINE, scripts


def make_run(fake_cluster, tmp_path, run_id='t1', fail=False):
    scripts(tmp_path)
    if fail:
        (tmp_path / 'clean.py').write_text("raise SystemExit(1)\n")
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    Manifest(str(path), _submit=False, run_id=run_id).open().submit()
    run = Run.load(run_id)
    run.refresh()
    return run


def text_of(widget) -> str:
    r = widget.render()
    return getattr(r, 'plain', str(r))


def test_design_system_tokens():
    assert ds.glyph('RUNNING') == '◐' and ds.glyph('COMPLETED') == '✓' and ds.glyph('SKIPPED') == '–'
    assert ds.glyph('OUT_OF_MEMORY') == '×' and ds.glyph('CANCELLED') == '⊘' and ds.glyph('PENDING') == '○'
    assert ds.color('COMPLETED', 'dark') == '#5ccb8a' and ds.color('FAILED', 'light') == '#c42b32'
    assert ds.duration(42) == '42s' and ds.duration(187) == '3m 07s' and ds.duration(3852) == '1h 04m 12s'
    assert {t.name for t in ds.textual_themes()} == {'catena-dark', 'catena-light'}


def test_monitor_shows_run(fake_cluster, tmp_path):
    run = make_run(fake_cluster, tmp_path)

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            header = text_of(app.query_one('#header', Static))
            assert 'run t1' in header and '✓ 2 completed' in header and 'COMPLETED' in header
            jobs = app.query_one('#jobs', DataTable)
            assert jobs.row_count == 2
            first = jobs.get_row_at(0)
            assert first[0].plain == 'clean' and first[1].plain == '✓ COMPLETED'
            assert str(first[1].style) == '#5ccb8a'                  # state-completed (dark)
            details = text_of(app.query_one('#details', Static))
            assert 'fake-node' in details and 'rates' in details
            await pilot.press('down')                                # select 'report'
            await pilot.pause()
            assert app.selected == 'report'
            assert 'rates ← clean.rates' in text_of(app.query_one('#details', Static))
            await pilot.press('v')
            assert app.query_one(TabbedContent).active == 'events-tab'
            assert app.query_one('#events', DataTable).row_count > 0
            await pilot.press('t')
            assert app.theme == 'catena-light' and app.mode == 'light'
            first = app.query_one('#jobs', DataTable).get_row_at(0)
            assert str(first[1].style) == '#1e7a45'                  # state-completed (light)
            await pilot.press('e')
            assert app.stream == 'err' and app.query_one(TabbedContent).active == 'logs-tab'
            await pilot.press('c')                                   # finished: nothing to cancel
            await pilot.press('q')

    asyncio.run(go())


def test_monitor_failed_run(fake_cluster, tmp_path):
    run = make_run(fake_cluster, tmp_path, 't2', fail=True)

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=False)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            header = text_of(app.query_one('#header', Static))
            assert '× 1 failed' in header and '– 1 skipped' in header and 'FAILED' in header
            rows = [app.query_one('#jobs', DataTable).get_row_at(i)[1].plain for i in range(2)]
            assert rows == ['× FAILED', '– SKIPPED']

    asyncio.run(go())


def test_monitor_refresh_in_background(fake_cluster, tmp_path):
    run = make_run(fake_cluster, tmp_path, 't3')

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=True)
        async with app.run_test(size=(120, 30)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert 'updated' in text_of(app.query_one('#status', Static))

    asyncio.run(go())
