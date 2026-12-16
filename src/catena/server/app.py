# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
The HTTP API (FastAPI). Everything a client needs: clusters, manifests
(validate, plan, YAML <-> graph), runs (submit, list, detail, cancel), the
monitor (DAG with live states, timeline, job details, events, logs, Lux
outputs) and live updates over server-sent events.

Desktop mode (the default): binds to 127.0.0.1 and requires a bearer token,
written with the address to ~/.catena/serve.json (readable by you only) so
local clients can find it. EventSource can't send headers, so `?token=` works
too.
"""
from __future__ import annotations

import json
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import yaml
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse

from .. import __version__
from ..executors import FINAL_STATES
from ..graph import graph_to_yaml, manifest_to_graph, yaml_to_graph
from ..runs import Run, RunNotFound
from ..store import open_store

API = '/api/v1'


from .schemas import GraphIn, ManifestIn, RunIn, SessionIn  # noqa: E402


# ---------- helpers ----------

def _manifest_file(body: ManifestIn):
    """(path, cleanup) for a manifest given by path or as text."""
    if body.path:
        p = Path(body.path).expanduser()
        if not p.is_file():
            raise HTTPException(404, f"manifest not found: {p}")
        return p, None
    if body.yaml is None:
        raise HTTPException(422, "give the manifest as `path` or `yaml`")
    base = Path(body.base_dir or '.').expanduser()
    if not base.is_dir():
        raise HTTPException(404, f"base_dir not found: {base}")
    tmp = tempfile.NamedTemporaryFile('w', suffix='.yml', prefix='.catena-api-',
                                      dir=base, delete=False)
    tmp.write(body.yaml)
    tmp.close()
    return Path(tmp.name), Path(tmp.name)


def _manifest(body: ManifestIn, run_id: Optional[str] = None):
    from ..jobs.factory import Manifest
    path, cleanup = _manifest_file(body)
    m = Manifest(str(path), _submit=False, run_id=run_id, lux_root=body.lux_root,
                 cluster=body.cluster)
    return m, path, cleanup


def _run(run_id: str, refresh: bool = False) -> Run:
    try:
        run = Run.load(run_id)
    except RunNotFound as e:
        raise HTTPException(404, str(e))
    if refresh:
        try:
            run.refresh()
        except Exception as e:                    # stored data is still useful
            run.record['refresh_error'] = str(e)
    return run


def _dag(run: Run) -> Dict[str, Any]:
    """Nodes (with live states) and edges of a run, in the graph JSON shape."""
    nodes, edges = [], []
    for j in run.jobs:
        d = j.stored_details()
        nodes.append({'id': j.name, 'data': {'state': j.state, 'jobid': j.jobid,
                                             'outputs': j.row.get('outputs') or [],
                                             'exit_code': d.exit_code if d else None,
                                             'reason': d.reason if d else None}})
        for kind, parents in j.depends_on.items():
            for p in parents:
                edges.append({'id': f'{p}->{j.name}', 'source': p, 'target': j.name, 'kind': kind})
        for local, ref in (j.row.get('inputs') or {}).items():
            p, _, out = str(ref).partition('.')
            edges.append({'id': f'{p}.{out}->{j.name}.{local}', 'source': p, 'sourceHandle': out,
                          'target': j.name, 'targetHandle': local, 'kind': 'data'})
    return {'nodes': nodes, 'edges': edges}


def _summary(run: Run) -> Dict[str, Any]:
    r = dict(run.record)
    r.pop('jobs', None)
    counts: Dict[str, int] = {}
    for j in run.jobs:
        counts[j.state or 'UNKNOWN'] = counts.get(j.state or 'UNKNOWN', 0) + 1
    r['counts'] = counts
    return r


def _sse(event: str, data: Any, id: Optional[int] = None) -> str:
    head = f'id: {id}\n' if id is not None else ''
    return f'{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n'


# ---------- app ----------

def create_app(token: Optional[str] = None, poll: float = 5.0,
               cors_origins: Optional[List[str]] = None) -> FastAPI:
    """The FastAPI app. `token=None` disables auth (tests, trusted setups)."""
    app = FastAPI(title='catena', version=__version__,
                  description='HTTP API of catena: pipelines, runs and the job monitor.',
                  openapi_url=f'{API}/openapi.json', docs_url=f'{API}/docs')
    if cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cors_origins,
                           allow_methods=['*'], allow_headers=['*'])

    def auth(request: Request):
        if token is None:
            return
        given = request.headers.get('authorization', '').removeprefix('Bearer ').strip() \
            or request.query_params.get('token', '')
        if not secrets.compare_digest(given, token):
            raise HTTPException(401, 'missing or wrong token (see ~/.catena/serve.json)')

    secured = [Depends(auth)]

    @app.get(f'{API}/health', tags=['server'])
    def health():
        return {'ok': True, 'version': __version__}

    # ---- clusters ----

    @app.get(f'{API}/clusters', tags=['clusters'], dependencies=secured)
    def clusters(config: Optional[str] = None):
        from ..models import CatenaConfig
        conf = CatenaConfig.read(config)
        out = []
        for name in conf.cluster_profiles():
            p = conf.get_profile(name)
            out.append({'name': name, 'backend': getattr(p, 'backend', 'slurm'),
                        'api_host': getattr(p, 'api_host', None),
                        'api_version': getattr(p, 'api_version', None),
                        'auth': getattr(p, 'auth', None),
                        'remote': bool(getattr(p, 'work_dir', None)),
                        'work_dir': getattr(p, 'work_dir', None)})
        return out

    @app.get(f'{API}/clusters/{{name}}/check', tags=['clusters'], dependencies=secured)
    def cluster_check(name: str, config: Optional[str] = None):
        from ..lib.slurmrest import SlurmREST
        try:
            client = SlurmREST(f'{name}@{config}' if config else name)
            cred = client.credentials.credential()
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        result = client.check()
        result.update(user=cred.user, token_source=cred.source,
                      token_expires=cred.expires_at, endpoint=client.endpoint.describe())
        return result

    @app.get(f'{API}/clusters/{{name}}/nodes', tags=['clusters'], dependencies=secured)
    def nodes(name: str, config: Optional[str] = None, partition: Optional[str] = None):
        """Compute nodes and their load now: CPUs, load, memory (for the resource view)."""
        from ..executors import executor_for
        try:
            return [n.to_dict() for n in executor_for(f'{name}@{config}' if config else name)
                    .nodes(partition)]
        except Exception as e:
            raise HTTPException(502, str(e))

    @app.get(f'{API}/clusters/{{name}}/partitions', tags=['clusters'], dependencies=secured)
    def partitions(name: str, config: Optional[str] = None):
        import requests
        from ..lib.slurmrest import SlurmREST, read_json
        client = SlurmREST(f'{name}@{config}' if config else name)
        r = requests.get(f'{client.base}/partitions', headers=client.headers(),
                         **client.endpoint.request_kwargs())
        data = read_json(r, client.profile.api_version)
        out = []
        for p in data.get('partitions', []):
            nodes = p.get('nodes') or {}
            out.append({'name': p.get('name'),
                        'nodes': nodes.get('configured') if isinstance(nodes, dict) else nodes,
                        'total_nodes': (nodes.get('total') if isinstance(nodes, dict) else None),
                        'state': (p.get('partition') or {}).get('state'),
                        'max_time': p.get('maximums', {}).get('time')})
        return out

    # ---- manifests ----

    @app.post(f'{API}/manifests/validate', tags=['manifests'], dependencies=secured)
    def validate(body: ManifestIn):
        m, _, cleanup = _manifest(body)
        try:
            dag = m.plan()
            return {'ok': True, 'jobs': len(dag), 'dependencies': dag.number_of_edges()}
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        finally:
            if cleanup:
                cleanup.unlink(missing_ok=True)

    @app.post(f'{API}/manifests/plan', tags=['manifests'], dependencies=secured)
    def plan(body: ManifestIn):
        m, path, cleanup = _manifest(body)
        try:
            dag = m.plan()
            graph = yaml_to_graph(path.read_text())
            order = dag.order()
            return {'graph': graph, 'order': order, 'cluster_profile': m.cluster_profile,
                    'remote': m.remote, 'lux_root': m.lux_root}
        except (ValueError, RuntimeError) as e:
            raise HTTPException(422, str(e))
        finally:
            if cleanup:
                cleanup.unlink(missing_ok=True)

    @app.post(f'{API}/manifests/to-graph', tags=['manifests'], dependencies=secured)
    def to_graph(body: ManifestIn):
        text = Path(body.path).expanduser().read_text() if body.path else body.yaml
        if text is None:
            raise HTTPException(422, "give the manifest as `path` or `yaml`")
        return yaml_to_graph(text)

    @app.post(f'{API}/manifests/to-yaml', tags=['manifests'], dependencies=secured,
              response_class=PlainTextResponse)
    def to_yaml(body: GraphIn):
        try:
            return graph_to_yaml(body.graph)
        except (ValueError, KeyError) as e:
            raise HTTPException(422, str(e))

    # ---- runs ----

    @app.get(f'{API}/runs', tags=['runs'], dependencies=secured)
    def runs(limit: int = 20):
        return open_store().list_runs(limit)

    @app.post(f'{API}/runs', tags=['runs'], dependencies=secured, status_code=201)
    def submit(body: RunIn):
        m, _, cleanup = _manifest(body, run_id=body.run_id)
        try:
            m.open()
            m.submit()
        except (ValueError, RuntimeError, FileNotFoundError) as e:
            raise HTTPException(422, str(e))
        finally:
            if cleanup:
                cleanup.unlink(missing_ok=True)
        return _summary(_run(m.run_id))

    @app.get(f'{API}/runs/{{run_id}}', tags=['runs'], dependencies=secured)
    def run_detail(run_id: str, refresh: bool = True):
        run = _run(run_id, refresh)
        return {'run': _summary(run), 'dag': _dag(run), 'timeline': run.timeline()}

    @app.post(f'{API}/runs/{{run_id}}/cancel', tags=['runs'], dependencies=secured)
    def cancel(run_id: str):
        run = _run(run_id, refresh=True)
        cancelled = []
        for j in run.jobs:
            if j.jobid is not None and j.state not in FINAL_STATES:
                try:
                    run.executor.cancel(j.jobid)
                except Exception as e:
                    raise HTTPException(502, f"cancelling {j.name}: {e}")
                run.store.record_state(run.run_id, j.name, 'CANCELLED')
                cancelled.append(j.name)
        run.store.add_event(run.run_id, None, 'run_cancelled', {'jobs': cancelled})
        run.reload()
        if run.done:
            run.store.finish_run(run.run_id, 'CANCELLED')
        return {'cancelled': cancelled}

    @app.get(f'{API}/runs/{{run_id}}/timeline', tags=['monitor'], dependencies=secured)
    def timeline(run_id: str, refresh: bool = False):
        return _run(run_id, refresh).timeline()

    @app.get(f'{API}/runs/{{run_id}}/events', tags=['monitor'], dependencies=secured)
    def events(run_id: str, job: Optional[str] = None, after: int = 0, refresh: bool = False):
        return [e for e in _run(run_id, refresh).events(job) if e['id'] > after]

    @app.get(f'{API}/runs/{{run_id}}/jobs/{{job}}', tags=['monitor'], dependencies=secured)
    def job_detail(run_id: str, job: str):
        run = _run(run_id)
        try:
            j = run.job(job)
        except KeyError as e:
            raise HTTPException(404, str(e).strip('"'))
        d = j.details()
        return {'name': j.name, 'jobid': j.jobid, 'state': j.state,
                'depends_on': j.depends_on, 'inputs': j.row.get('inputs') or {},
                'outputs': j.row.get('outputs') or [],
                'details': d.to_dict() if d else None,
                'log_paths': {'out': j.log_path('out'), 'err': j.log_path('err')}}

    @app.get(f'{API}/runs/{{run_id}}/jobs/{{job}}/metrics', tags=['monitor'], dependencies=secured)
    def job_metrics(run_id: str, job: str, after: float = 0):
        """The job's resource samples (cpu %, rss_mb, gpu…) and its allocation; `after` = ts."""
        run = _run(run_id)
        try:
            j = run.job(job)
        except KeyError as e:
            raise HTTPException(404, str(e).strip('"'))
        return {'allocation': j.allocation(),
                'samples': [m for m in j.metrics() if m.get('ts', 0) > after]}

    @app.get(f'{API}/runs/{{run_id}}/jobs/{{job}}/logs', tags=['monitor'], dependencies=secured,
             response_class=PlainTextResponse)
    def logs(run_id: str, job: str, stream: str = Query('out', pattern='^(out|err)$'),
             offset: int = 0):
        from ..lib.files import FileAccessError
        run = _run(run_id)
        try:
            text = run.job(job).logs(stream)
        except KeyError as e:
            raise HTTPException(404, str(e).strip('"'))
        except FileAccessError as e:
            raise HTTPException(409, str(e))
        if text is None:
            raise HTTPException(404, f"no {stream} log yet")
        return text[offset:]

    @app.get(f'{API}/runs/{{run_id}}/outputs', tags=['monitor'], dependencies=secured)
    def outputs(run_id: str):
        """Every declared Lux output: kind, format, rows, size, schema (from _lux.json)."""
        run = _run(run_id)
        root = f"{run.record['lux_root'].rstrip('/')}/{run.run_id}"
        out = []
        for j in run.jobs:
            for name in j.row.get('outputs') or []:
                path = f'{root}/{j.name}/{name}'
                item = {'job': j.name, 'output': name, 'path': path, 'sealed': False}
                try:
                    meta = run.files.read(f'{path}/_lux.json')
                except Exception as e:
                    item['error'] = str(e)
                    meta = None
                if meta:
                    item.update(sealed=True, manifest=json.loads(meta))
                out.append(item)
        return out

    @app.get(f'{API}/runs/{{run_id}}/outputs/{{job}}/{{output}}/preview', tags=['monitor'],
             dependencies=secured)
    def preview(run_id: str, job: str, output: str, rows: int = Query(20, le=1000)):
        """First rows of a table output (runs whose data is on this machine's filesystem)."""
        run = _run(run_id)
        if run.record.get('remote'):
            raise HTTPException(409, "previews of remote runs come with the Rust Lux (v0.8.0)")
        path = Path(run.record['lux_root']) / run.run_id / job / output
        if not (path / '_lux.json').is_file():
            raise HTTPException(404, f"{job}.{output} isn't sealed yet")
        meta = json.loads((path / '_lux.json').read_text())
        if meta.get('kind') != 'table':
            return {'kind': meta.get('kind'), 'files': meta.get('files'), 'rows': None}
        import pyarrow.dataset as ds
        data = ds.dataset(str(path), format=meta.get('format', 'parquet'),
                          exclude_invalid_files=True)
        table = data.head(rows)
        return {'kind': 'table', 'schema': [{'name': f.name, 'type': str(f.type)}
                                            for f in table.schema],
                'rows': table.to_pylist(), 'total_rows': meta.get('rows')}

    # ---- live updates ----

    @app.get(f'{API}/runs/{{run_id}}/stream', tags=['live'], dependencies=secured)
    def stream(run_id: str, interval: float = Query(None, ge=0.5)):
        """
        Server-sent events while the run is live: `state` (a job changed),
        `event` (any new run event, including the job driver's), `run`
        (summary), then `end`. Reconnect with Last-Event-ID / `?after=`.
        """
        every = interval or poll

        def gen() -> Iterator[str]:
            run = _run(run_id)
            last_id = 0
            states: Dict[str, Optional[str]] = {}
            while True:
                try:
                    run.refresh()
                except Exception as e:
                    yield _sse('warning', {'message': str(e)})
                for j in run.jobs:
                    if states.get(j.name) != j.state:
                        states[j.name] = j.state
                        yield _sse('state', {'job': j.name, 'state': j.state})
                for e in run.events():
                    if e['id'] > last_id:
                        last_id = e['id']
                        yield _sse('event', e, id=e['id'])
                yield _sse('run', _summary(run))
                if run.done:
                    yield _sse('end', {'status': run.status})
                    return
                time.sleep(every)

        return StreamingResponse(gen(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache'})

    @app.get(f'{API}/runs/{{run_id}}/jobs/{{job}}/logs/stream', tags=['live'], dependencies=secured)
    def log_stream(run_id: str, job: str, stream: str = Query('out', pattern='^(out|err)$'),
                   interval: float = Query(2.0, ge=0.5)):
        """Server-sent `log` events with new text until the job ends, then `end`."""
        run = _run(run_id)
        try:
            j = run.job(job)
        except KeyError as e:
            raise HTTPException(404, str(e).strip('"'))

        def gen() -> Iterator[str]:
            try:
                for chunk in j.follow(stream, poll=interval):
                    yield _sse('log', {'text': chunk})
            except Exception as e:
                yield _sse('warning', {'message': str(e)})
            yield _sse('end', {})

        return StreamingResponse(gen(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache'})

    # ---- code-server sessions ----

    from .sessions import router as sessions_router
    app.include_router(sessions_router, prefix=f'{API}/sessions', dependencies=secured)

    return app


def write_discovery(host: str, port: int, token: Optional[str]) -> Path:
    """~/.catena/serve.json, readable by the user only, so local clients find the server."""
    from ..store import catena_home
    path = catena_home() / 'serve.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(json.dumps({'url': f'http://{host}:{port}', 'token': token,
                                'version': __version__}))
    return path


def remove_discovery(token: Optional[str]) -> bool:
    """Remove ~/.catena/serve.json when the server stops, if it still describes this server.

    Another `catena serve` started since then rewrote the file with its own token: that
    one is left alone. Returns True when the file was removed."""
    from ..store import catena_home
    path = catena_home() / 'serve.json'
    try:
        if json.loads(path.read_text()).get('token') != token:
            return False
        path.unlink()
        return True
    except (OSError, ValueError):
        return False
