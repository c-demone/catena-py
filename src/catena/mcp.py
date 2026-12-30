# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
`catena mcp`: catena as tools for AI assistants, over the Model Context Protocol.

Any MCP client (Claude, ChatGPT, Gemini, GitHub Copilot in VS Code or code-server)
starts `catena mcp` and can then look at runs, jobs, logs, outputs, clusters and
manifests. Every tool goes through catena's HTTP API, so on a team server the
assistant acts as the signed-in user with their roles and sees nothing they couldn't.

Where the API is:
    --server URL (or $CATENA_SERVER_URL) with --token / $CATENA_SERVER_TOKEN
                        a team server, or any running `catena serve`
    otherwise           this machine's catena, in-process (the same run store and
                        config as the CLI); falls back to a running `catena serve`

This release has read-only tools. Tools that change things (submit, retry, cancel)
come later as separate tools the client must confirm.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

#: how much log text one call returns at most
LOG_LIMIT = 20_000

INSTRUCTIONS = """\
catena runs pipelines of jobs (a manifest, usually catena.yml) on Slurm clusters.
A run has jobs; each job has a state (PENDING, RUNNING, COMPLETED, FAILED, …), logs
(out and err), events, resource samples and, for pipelines that pass data, outputs.
Start with list_runs or get_run('latest'). To find why a run failed, get_run shows
which job failed first; then job_logs(run, job, 'err') and job_events. For whether
jobs ask for the right memory, time and CPUs, list_pipelines then pipeline_insights.
These tools
only read: to change something, tell the user what to run (catena retry <run> …)."""


class ApiError(RuntimeError):
    pass


class Api:
    """GET against catena's HTTP API (/api/v1), however it's reached."""

    def get(self, path: str, **params: Any) -> Any:
        raise NotImplementedError

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        """Only for read-only POSTs (validate and plan a manifest)."""
        raise NotImplementedError


class HttpApi(Api):

    def __init__(self, url: str, token: Optional[str] = None):
        import requests
        self.url = url.rstrip('/')
        if not self.url.endswith('/api/v1'):
            self.url += '/api/v1'
        self.session = requests.Session()
        if token:
            self.session.headers['Authorization'] = f'Bearer {token}'

    def _check(self, r) -> Any:
        if r.status_code >= 400:
            try:
                detail = r.json().get('detail')
            except Exception:
                detail = r.text[:300]
            raise ApiError(f"{r.status_code}: {detail}")
        if not r.content:
            return None
        if 'json' in r.headers.get('content-type', ''):
            return r.json()
        return r.text

    timeout: Optional[float] = 60

    def get(self, path: str, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None}
        kw = {'timeout': self.timeout} if self.timeout else {}
        return self._check(self.session.get(self.url + path, params=params, **kw))

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        kw = {'timeout': self.timeout} if self.timeout else {}
        return self._check(self.session.post(self.url + path, json=body, **kw))


class LocalApi(HttpApi):
    """This machine's catena in-process, as `catena serve` would serve it."""

    timeout = None

    def __init__(self):
        try:
            from fastapi.testclient import TestClient
        except RuntimeError as e:                    # starlette without httpx
            raise ImportError(str(e)) from None
        import logging
        from .server.app import create_app
        logging.getLogger('httpx').setLevel(logging.WARNING)   # stderr is the client's log
        self.url = '/api/v1'
        self.session = TestClient(create_app(token=None, poll=2.0))


def connect(server: Optional[str] = None, token: Optional[str] = None) -> Api:
    server = server or os.environ.get('CATENA_SERVER_URL')
    token = token or os.environ.get('CATENA_SERVER_TOKEN')
    if server:
        return HttpApi(server, token)
    try:
        return LocalApi()
    except ImportError:
        pass
    from .store import catena_home
    found = catena_home() / 'serve.json'
    if found.is_file():
        d = json.loads(found.read_text())
        return HttpApi(d['url'], d.get('token'))
    raise ApiError("catena mcp needs catena's server parts (pip install 'catena[mcp]') "
                   "or a running `catena serve`")


# ---------- the tools, as plain functions (tested without an MCP client) ----------

def _brief_run(r: Dict[str, Any]) -> Dict[str, Any]:
    keep = ('run_id', 'status', 'manifest', 'profile', 'owner', 'submitted', 'finished',
            'parent_run', 'counts', 'job_count', 'completed', 'remote')
    return {k: r[k] for k in keep if k in r}


class Tools:

    def __init__(self, api: Api):
        self.api = api

    def list_runs(self, cluster: Optional[str] = None, status: Optional[str] = None,
                  limit: int = 20) -> List[Dict[str, Any]]:
        """Recent runs, newest first: id, status, manifest, cluster, owner, times.
        `status` filters (RUNNING, COMPLETED, FAILED, CANCELLED)."""
        runs = self.api.get('/runs', limit=max(1, min(limit, 200)))
        out = [_brief_run(r) for r in runs]
        if cluster:
            out = [r for r in out if (r.get('profile') or '').split('@')[0] == cluster]
        if status:
            out = [r for r in out if (r.get('status') or '').upper() == status.upper()]
        return out

    def get_run(self, run_id: str = 'latest') -> Dict[str, Any]:
        """One run (an id, or 'latest'): its status, every job's state, Slurm id,
        exit code and dependencies, and which job failed first."""
        d = self.api.get(f'/runs/{run_id}')
        jobs = []
        for n in d['dag']['nodes']:
            data = n.get('data', {})
            jobs.append({k: data.get(k) for k in ('state', 'jobid', 'exit_code', 'reason',
                                                  'start', 'end', 'array')
                         if data.get(k) is not None} | {'job': n['id']})
        edges = [{'from': e['source'], 'to': e['target'], 'kind': e.get('kind')}
                 for e in d['dag'].get('edges', [])]
        failed = [j['job'] for j in jobs if j.get('state') in ('FAILED', 'TIMEOUT',
                                                                'OUT_OF_MEMORY', 'NODE_FAIL')]
        return {'run': _brief_run(d['run']), 'jobs': jobs, 'depends': edges,
                'first_failed': failed[0] if failed else None}

    def job_details(self, run_id: str, job: str) -> Dict[str, Any]:
        """A job's settings and Slurm details: resources asked for, partition, nodes,
        times, exit code, the job script's path."""
        return self.api.get(f'/runs/{run_id}/jobs/{job}')

    def job_logs(self, run_id: str, job: str, stream: str = 'err',
                 tail_lines: int = 200, task: Optional[int] = None) -> Dict[str, Any]:
        """The end of a job's log: stream 'out' or 'err', the last `tail_lines` lines
        (at most about 20,000 characters). `task` picks one task of a job array."""
        text = self.api.get(f'/runs/{run_id}/jobs/{job}/logs', stream=stream, task=task) or ''
        lines = text.splitlines()[-max(1, tail_lines):]
        return {'job': job, 'stream': stream, 'lines': len(lines),
                'text': '\n'.join(lines)[-LOG_LIMIT:]}

    def job_events(self, run_id: str, job: Optional[str] = None) -> List[Dict[str, Any]]:
        """What happened, in order: state changes, the job driver's steps (staging
        data in and out, sealing outputs), retries and errors."""
        return self.api.get(f'/runs/{run_id}/events', job=job)

    def job_metrics(self, run_id: str, job: str) -> Dict[str, Any]:
        """A job's resource samples (CPU %, memory, GPU) next to what it asked for:
        use it to tell whether a job needs more, or less, memory or time."""
        r = self.api.get(f'/runs/{run_id}/jobs/{job}/metrics')
        samples = r.get('samples') or []
        if len(samples) > 200:                      # keep the shape, not every point
            step = len(samples) / 200
            r['samples'] = [samples[int(i * step)] for i in range(200)]
        return r

    def run_outputs(self, run_id: str) -> List[Dict[str, Any]]:
        """The data a run's jobs produced (Lux outputs): name, kind, format, rows, size."""
        return self.api.get(f'/runs/{run_id}/outputs')

    def preview_output(self, run_id: str, job: str, output: str, rows: int = 20) -> Any:
        """The first rows of a table a job produced."""
        return self.api.get(f'/runs/{run_id}/outputs/{job}/{output}/preview',
                            rows=max(1, min(rows, 200)))

    def list_clusters(self) -> List[Dict[str, Any]]:
        """The clusters this catena knows, with their settings (no secrets)."""
        return self.api.get('/clusters')

    def cluster_partitions(self, cluster: str) -> Any:
        """A cluster's partitions with their nodes and how many are idle."""
        return self.api.get(f'/clusters/{cluster}/partitions')

    def list_pipelines(self) -> List[Dict[str, Any]]:
        """Pipelines with recorded runs, most recently run first: the key insights take
        (`pipeline`), a short name, how many runs, when it last ran."""
        return self.api.get('/pipelines')

    def pipeline_insights(self, pipeline: str, job: Optional[str] = None,
                          window: Optional[int] = None) -> Dict[str, Any]:
        """Per job of a pipeline, over its recent runs: CPUs, memory and time asked for
        against used, queue wait, core-hours, how it ended, and recommendations for the
        next run, each with its reason. `pipeline` is a key or short name from
        list_pipelines. Use it for "which jobs waste memory?" or "why does this keep
        timing out?". Applying one is the user's step: `catena insights <p> --apply <job>`."""
        from urllib.parse import quote
        return self.api.get(f'/pipelines/{quote(pipeline, safe="/")}/insights', job=job,
                            window=window)

    def validate_manifest(self, path: Optional[str] = None,
                          yaml: Optional[str] = None) -> Any:
        """Check a manifest (a file path on the catena server's machine, or its YAML
        text) and list any problems."""
        return self.api.post('/manifests/validate', _manifest_body(path, yaml))

    def plan_manifest(self, path: Optional[str] = None, yaml: Optional[str] = None) -> Any:
        """What running a manifest would submit: each job, its dependencies and the
        Slurm settings, without submitting anything."""
        return self.api.post('/manifests/plan', _manifest_body(path, yaml))


def _manifest_body(path: Optional[str], yaml: Optional[str]) -> Dict[str, Any]:
    if not path and yaml is None:
        raise ApiError('give the manifest as `path` or as `yaml` text')
    return {'path': path} if path else {'yaml': yaml}


TOOL_NAMES = [n for n in vars(Tools) if not n.startswith('_')]


def build_server(api: Api):
    """The MCP server with every tool registered (read-only, so marked as such)."""
    from mcp.server.mcpserver import MCPServer
    try:
        from mcp.types import ToolAnnotations
    except ImportError:                                     # pragma: no cover
        ToolAnnotations = None
    from . import __version__
    server = MCPServer('catena', instructions=INSTRUCTIONS, version=__version__)
    tools = Tools(api)
    for name in TOOL_NAMES:
        fn = getattr(tools, name)
        annotations = (ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                       openWorldHint=False) if ToolAnnotations else None)
        server.tool(name=name, description=fn.__doc__, annotations=annotations)(
            _wrap(fn))
    return server


def _wrap(fn):
    import functools

    @functools.wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            # the assistant sees what went wrong and can say so, or try something else
            return {'error': str(e)}
    return call


def main(server: Optional[str] = None, token: Optional[str] = None) -> int:
    build_server(connect(server, token)).run('stdio')
    return 0
