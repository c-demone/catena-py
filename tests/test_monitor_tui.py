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
            await pilot.press('j')                                   # jobs view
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
    # a run nobody has refreshed yet: the worker thread must bring it up to date
    scripts(tmp_path)
    path = write_manifest(tmp_path, fake_cluster.config, PIPELINE)
    Manifest(str(path), _submit=False, run_id='t3').open().submit()
    run = Run.load('t3')

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=True)
        async with app.run_test(size=(120, 30)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            status = text_of(app.query_one('#status', Static))
            assert 'updated' in status and 'could not' not in status, status
            assert app.last_error is None
            assert run.status == 'COMPLETED'                  # refreshed in the worker

    asyncio.run(go())


def test_graph_view_resources_and_navigation(fake_cluster, tmp_path):
    run = make_run(fake_cluster, tmp_path, 't4')

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=True)
        async with app.run_test(size=(150, 44)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            dag = app.query_one('#dag')
            drawn = dag.render().plain
            assert '✓ clean' in drawn and '✓ report' in drawn and '▶' in drawn and '#100' in drawn
            node_panel = text_of(app.query_one('#node-res', Static))
            assert 'fake-node' in node_panel and '75%' in node_panel and '6/8G' in node_panel
            job_panel = app.query_one('#job-res', Static)
            assert 'clean · #100' in str(job_panel.border_title)
            await pilot.press('right')                               # clean -> report
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.selected == 'report' and '┏' in dag.render().plain
            await pilot.press('enter')                               # open details
            await pilot.pause()
            assert app.query_one('ContentSwitcher').current == 'jobs-view'
            assert app.query_one(TabbedContent).active == 'details-tab'
            await pilot.press('g')
            assert app.query_one('ContentSwitcher').current == 'graph-view'

    asyncio.run(go())


def test_job_panel_draws_samples(fake_cluster, tmp_path):
    run = make_run(fake_cluster, tmp_path, 't5')

    async def go():
        app = MonitorApp(run, poll=60, refresh_on_start=False)
        async with app.run_test(size=(150, 44)) as pilot:
            app.metrics['clean'] = ({'cpus': 4, 'mem_mb': 1024, 'host': 'fake-node'},
                                    [{'ts': i, 'cpu': 50.0 * i, 'rss_mb': 100 * i, 'procs': 2,
                                      'gpu': 90.0, 'gpu_mem_mb': 30000, 'gpu_mem_total_mb': 40960}
                                     for i in range(1, 8)])
            app.render_resources()
            await pilot.pause()
            text = text_of(app.query_one('#job-res', Static))
            assert '350% of 4 cores' in text and '700 MB / 1.0 GB' in text and '90%' in text
            assert any(ch in text for ch in '⣿⣶⣤⣀')                 # braille graph

    asyncio.run(go())
