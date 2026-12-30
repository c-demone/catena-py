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

Multi-user servers (the enterprise edition) plug in through `catena.identity`:
an Authenticator turns each request into a signed-in Principal, runs and
sessions belong to whoever started them, and a CredentialVault keeps each
user's own Slurm token. Plug-ins are found under the `catena.plugins` entry
points and get the app to add routes and set the authenticator.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import threading
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import anyio
import yaml
from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse

from .. import __version__
from ..graph import graph_to_yaml, manifest_to_graph, yaml_to_graph
from ..audit import record as audit, request_source
from ..lib.credentials import CredentialError
from ..identity import (AuthenticationError, Authenticator, can_see, current, set_current,
                        vault)
from ..runs import Run, RunNotFound
from ..store import open_store

API = '/api/v1'


from .schemas import (ApplyIn, ClusterIn, MyClusterIn, GraphIn, ManifestIn, RetryIn, RunIn, SessionIn,  # noqa: E402
                      TokenIn)


# ---------- helpers ----------

class TokenAuthenticator(Authenticator):
    """Desktop mode: one bearer token for the one local user (no principal: catena
    acts as itself, as on the command line)."""

    def __init__(self, token: Optional[str]):
        self.token = token

    def authenticate(self, request):
        if self.token is None:
            return None
        given = request.headers.get('authorization', '').removeprefix('Bearer ').strip() \
            or request.query_params.get('token', '')
        if not secrets.compare_digest(given, self.token):
            raise AuthenticationError('missing or wrong token (see ~/.catena/serve.json)')
        return None

    def describe(self):
        return {'kind': 'token' if self.token else 'none'}


#: what a multi-user server lets clients do. Set by plug-ins:
#: `workspaces` a folder holding one folder per user ('/srv/catena/{user}'): manifest
#: paths and base_dir must be inside the signed-in user's
#: `limits` a function from the signed-in Principal to their catena.limits.Limits
#: (clusters, partitions, most a job may ask for, tuning bounds), or None for none
POLICY: Dict[str, Any] = {'multi_user': False, 'workspaces': None, 'limits': None}


def _limits_for(principal):
    """The signed-in user's submit limits (catena.limits), or None."""
    fn = POLICY.get('limits')
    if fn is None or principal is None:
        return None
    return fn(principal)


def _check_path(p: Path, what: str) -> Path:
    """In a multi-user server, `p` must be inside the signed-in user's workspace."""
    if not POLICY['multi_user']:
        return p
    from ..identity import expand_user
    root = expand_user(POLICY['workspaces'])
    if not root:
        raise HTTPException(403, f"this server doesn't accept a {what} on its filesystem; "
                                 f"send the manifest as `yaml`")
    root_path = Path(root).expanduser().resolve()
    resolved = p.expanduser().resolve()
    if resolved != root_path and root_path not in resolved.parents:
        raise HTTPException(403, f"{what} must be inside your workspace ({root_path})")
    return resolved


def _no_config_override(config: Optional[str]) -> None:
    if config and POLICY['multi_user']:
        raise HTTPException(403, "this server uses its own cluster configuration; "
                                 "leave out `config`")


def _manifest_file(body: ManifestIn):
    """
    (path, cleanup, base_dir) for a manifest given by path or as text. Text goes to a
    private temporary folder, never into base_dir (a project folder or a user's
    workspace); its relative paths still resolve against base_dir. `cleanup` is the
    temporary folder to remove when done, or None.
    """
    if body.path:
        _check_path(Path(body.path), 'manifest path')
        p = Path(body.path).expanduser()
        if not p.is_file():
            raise HTTPException(404, f"manifest not found: {p}")
        return p, None, None
    if body.yaml is None:
        raise HTTPException(422, "give the manifest as `path` or `yaml`")
    if POLICY['multi_user'] and not body.base_dir:
        from ..identity import expand_user
        body.base_dir = expand_user(POLICY['workspaces']) or None
    base = _check_path(Path(body.base_dir or '.'), 'base_dir').expanduser()
    if not base.is_dir():
        raise HTTPException(404, f"base_dir not found: {base}")
    tmpdir = Path(tempfile.mkdtemp(prefix='catena-api-'))
    path = tmpdir / 'manifest.yml'
    path.write_text(body.yaml)
    return path, tmpdir, base.resolve()


def _cleanup(tmp: Optional[Path]) -> None:
    """Removes a temporary manifest folder made by _manifest_file."""
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)


def _manifest(body: ManifestIn, run_id: Optional[str] = None):
    from ..jobs.factory import Manifest
    if POLICY['multi_user'] and body.cluster and '@' in body.cluster:
        raise HTTPException(403, "this server uses its own cluster configuration; "
                                 "give the cluster by name")
    path, cleanup, base = _manifest_file(body)
    partial = {}
    if isinstance(body, RunIn):
        if body.downstream and not body.only:
            raise HTTPException(422, "`downstream` needs `only` (the jobs to start from)")
        partial = dict(only=body.only, downstream=body.downstream, from_run=body.from_run,
                       partition=body.partition,
                       sample=(None if body.sample_mb is None
                               else body.sample_mb if body.sample_mb > 0 else -1))
    m = Manifest(str(path), _submit=False, run_id=run_id, lux_root=body.lux_root,
                 cluster=body.cluster, **partial)
    m.base_dir = base
    return m, path, cleanup


def _run(run_id: str, refresh: bool = False) -> Run:
    try:
        run = Run.load(run_id)
    except RunNotFound as e:
        raise HTTPException(404, str(e))
    if not can_see(run.record.get('owner')):
        raise HTTPException(404, f"no run '{run_id}'")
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
                                             'reused_from': j.reused_from,
                                             'array': ({'count': j.array.get('count'),
                                                        'tasks': j.task_counts()}
                                                       if j.array else None),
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


def _table_preview(source, meta: Dict[str, Any], rows: int) -> Dict[str, Any]:
    import pyarrow.dataset as ds
    data = ds.dataset(source, format=meta.get('format', 'parquet'),
                      exclude_invalid_files=isinstance(source, str))
    table = data.head(rows)
    return {'kind': 'table', 'schema': [{'name': f.name, 'type': str(f.type)}
                                        for f in table.schema],
            'rows': table.to_pylist(), 'total_rows': meta.get('rows')}


def _rows_in(path: str, meta: Dict[str, Any]) -> int:
    try:
        if meta.get('format', 'parquet') == 'parquet':
            import pyarrow.parquet as pq
            return pq.ParquetFile(path).metadata.num_rows
        import pyarrow.dataset as ds
        return ds.dataset(path, format=meta.get('format')).count_rows()
    except Exception:
        return 0


def _summary(run: Run) -> Dict[str, Any]:
    r = dict(run.record)
    r.pop('jobs', None)
    counts: Dict[str, int] = {}
    for j in run.jobs:
        counts[j.state or 'UNKNOWN'] = counts.get(j.state or 'UNKNOWN', 0) + 1
    r['counts'] = counts
    return r


def _last_event_id(request: Request, after: int = 0) -> int:
    """Where a reconnecting client left off: the Last-Event-ID header, else ?after=."""
    raw = request.headers.get('last-event-id')
    try:
        return max(int(raw), 0) if raw else after
    except ValueError:
        return after


# ---------- live streams ----------

_refresh_locks: Dict[str, threading.Lock] = {}
_refreshed_at: Dict[str, float] = {}
_locks_lock = threading.Lock()
_STREAM_THREADS: Optional[anyio.CapacityLimiter] = None


def _stream_threads() -> anyio.CapacityLimiter:
    """The threads log streams wait in (made on first use, inside the event loop)."""
    global _STREAM_THREADS
    if _STREAM_THREADS is None:
        _STREAM_THREADS = anyio.CapacityLimiter(256)
    return _STREAM_THREADS


def _shared_refresh(run: Run, every: float) -> None:
    """Refresh `run` from its cluster unless another stream of the same run did in the
    last `every` seconds; then just read what that refresh stored. One run watched by
    100 people costs the cluster one request per interval, not 100."""
    with _locks_lock:
        lock = _refresh_locks.setdefault(run.run_id, threading.Lock())
    with lock:
        last = _refreshed_at.get(run.run_id)
        # never refreshed: refresh now (not "0.0", which a machine up for less than
        # `every` seconds would count as recent)
        if last is None or time.monotonic() - last >= every:
            try:
                run.refresh()
            finally:
                _refreshed_at[run.run_id] = time.monotonic()
        else:
            run.reload()


def _sse(event: str, data: Any, id: Optional[int] = None) -> str:
    head = f'id: {id}\n' if id is not None else ''
    return f'{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n'


# ---------- app ----------

def load_plugins(names: Optional[List[str]] = None) -> List[Any]:
    """Installed `catena.plugins` entry points (only `names` when given)."""
    from importlib.metadata import entry_points
    found = []
    for ep in entry_points(group='catena.plugins'):
        if names is None or ep.name in names:
            found.append((ep.name, ep.load()))
    return found


def create_app(token: Optional[str] = None, poll: float = 5.0,
               cors_origins: Optional[List[str]] = None,
               authenticator: Optional[Authenticator] = None,
               plugins: Optional[List[Any]] = None, config: Optional[str] = None) -> FastAPI:
    """The FastAPI app. `token=None` disables auth (tests, trusted setups).

    `authenticator` replaces the token check; `plugins` is a list of (name, setup)
    pairs, each `setup(app)` called once the core routes exist (default: none;
    `catena serve` passes the installed ones). `config` is the server's catena config
    (default $CATENA_HOME/conf.yml, ~/.catena/conf.yml)."""
    app = FastAPI(title='catena', version=__version__,
                  description='HTTP API of catena: pipelines, runs and the job monitor.',
                  openapi_url=f'{API}/openapi.json', docs_url=f'{API}/docs')
    if cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cors_origins,
                           allow_methods=['*'], allow_headers=['*'])

    @app.middleware('http')
    async def audit_source(request: Request, call_next):
        # where the call came from, for the audit log (behind a proxy: X-Forwarded-For)
        fwd = request.headers.get('x-forwarded-for')
        token = request_source.set(fwd.split(',')[0].strip() if fwd else
                                   (request.client.host if request.client else None))
        try:
            return await call_next(request)
        finally:
            request_source.reset(token)

    POLICY.update(multi_user=False, workspaces=None, limits=None)
    app.state.authenticator = authenticator or TokenAuthenticator(token)
    app.state.plugins = []
    from ..clusters import in_store
    if config and in_store():
        raise ValueError('CATENA_CLUSTERS=store keeps cluster profiles in the run store; '
                         'leave out the config file')
    app.state.config = config

    async def auth(request: Request):
        a: Authenticator = request.app.state.authenticator
        try:
            principal = await run_in_threadpool(a.authenticate, request)
        except AuthenticationError as e:
            raise HTTPException(401, str(e) or 'not signed in',
                                headers={'WWW-Authenticate': 'Bearer'})
        request.state.principal = principal
        set_current(principal)          # for the rest of this request

    secured = [Depends(auth)]
    app.state.secured = secured

    @app.get(f'{API}/health', tags=['server'])
    def health():
        return {'ok': True, 'version': __version__,
                'plugins': [name for name, _ in request_plugins(app)]}

    @app.get(f'{API}/auth', tags=['server'])
    def auth_info():
        """How to sign in to this server (token, or the identity provider for SSO)."""
        a = app.state.authenticator
        return {**a.describe(), 'multi_user': bool(a.multi_user)}

    # ---- the signed-in user ----

    @app.get(f'{API}/me', tags=['me'], dependencies=secured)
    def me():
        p = current()
        if p is None:
            from ..lib.credentials import local_user
            return {'name': local_user(), 'single_user': True, 'roles': ['admin']}
        lim = _limits_for(p)
        return {**p.to_dict(), 'single_user': False,
                'limits': lim.to_dict() if lim is not None else None}

    def _per_user_profiles() -> List[str]:
        from ..models import CatenaConfig
        conf = CatenaConfig.read(app.state.config)
        return [n for n in conf.cluster_profiles()
                if getattr(conf.get_profile(n), 'identity', 'shared') == 'per_user']

    def _signed_in():
        p = current()
        if p is None:
            raise HTTPException(409, 'this is a single-user server: use `catena login`')
        if vault() is None:
            raise HTTPException(501, 'this server has no credential vault')
        return p

    @app.get(f'{API}/me/credentials', tags=['me'], dependencies=secured)
    def my_credentials():
        """Clusters that need your own Slurm token, and whether one is stored."""
        from ..lib.credentials import jwt_claims
        p = _signed_in()
        out = []
        for name in _per_user_profiles():
            token = vault().get_token(p, name)
            exp = jwt_claims(token).get('exp') if token else None
            out.append({'cluster': name, 'stored': bool(token), 'expires': exp})
        return out

    @app.put(f'{API}/me/credentials/{{cluster}}', tags=['me'], dependencies=secured,
             status_code=204)
    def store_credential(cluster: str, token: str = Body(..., embed=True)):
        """Store your Slurm token for a cluster (`scontrol token` prints one)."""
        from ..lib.credentials import CredentialError, jwt_claims
        p = _signed_in()
        if cluster not in _per_user_profiles():
            raise HTTPException(404, f"cluster '{cluster}' doesn't take per-user tokens")
        token = token.strip()
        try:
            jwt_claims(token)
        except CredentialError as e:
            raise HTTPException(422, str(e))
        vault().set_token(p, cluster, token)
        audit('credentials.store', cluster)

    @app.delete(f'{API}/me/credentials/{{cluster}}', tags=['me'], dependencies=secured,
                status_code=204)
    def delete_credential(cluster: str):
        p = _signed_in()
        if not vault().delete_token(p, cluster):
            raise HTTPException(404, f"no token stored for '{cluster}'")
        audit('credentials.delete', cluster)

    # ---- your own ssh key for reading files on a cluster (team servers) ----

    def _ssh_cluster(cluster: str) -> None:
        from ..models import CatenaConfig
        if cluster not in CatenaConfig.read(app.state.config).cluster_profiles():
            raise HTTPException(404, f"no cluster '{cluster}'")

    def _key_info(p, cluster: str, public: Optional[str]) -> Dict[str, Any]:
        return {'cluster': cluster, 'public_key': public,
                # restrict: no forwarding, no terminal; catena only runs cat and ls
                'authorized_keys': f"restrict {public}" if public else None}

    @app.get(f'{API}/me/ssh-keys/{{cluster}}', tags=['me'], dependencies=secured)
    def my_ssh_key(cluster: str):
        """Your ssh key for reading logs on a cluster: its public half, or null."""
        from ..lib.files import public_key, user_key
        p = _signed_in()
        _ssh_cluster(cluster)
        private = user_key(p.name, cluster)
        return _key_info(p, cluster, public_key(private) if private else None)

    @app.post(f'{API}/me/ssh-keys/{{cluster}}', tags=['me'], dependencies=secured,
              status_code=201)
    def make_my_ssh_key(cluster: str):
        """Make a new ssh key for reading your logs on a cluster (replacing any you had).
        Add the returned `authorized_keys` line to ~/.ssh/authorized_keys on the cluster;
        catena then reads your runs' files as you. The private half never leaves the
        server's vault."""
        from ..lib.files import FileAccessError, make_user_key
        p = _signed_in()
        _ssh_cluster(cluster)
        try:
            public = make_user_key(p.name, cluster)
        except FileAccessError as e:
            raise HTTPException(501, str(e))
        audit('ssh_keys.create', cluster)
        return _key_info(p, cluster, public)

    @app.delete(f'{API}/me/ssh-keys/{{cluster}}', tags=['me'], dependencies=secured,
                status_code=204)
    def delete_my_ssh_key(cluster: str):
        from ..lib.files import delete_user_key
        p = _signed_in()
        if not delete_user_key(p.name, cluster):
            raise HTTPException(404, f"no ssh key for '{cluster}'")
        audit('ssh_keys.delete', cluster)

    # ---- clusters ----

    @app.get(f'{API}/clusters', tags=['clusters'], dependencies=secured)
    def clusters(config: Optional[str] = None):
        """Every cluster profile, with whether a sign-in is stored for it."""
        _no_config_override(config)
        from ..clusters import list_clusters
        return list_clusters(config or app.state.config)

    def _admin_only(action: str = 'clusters', target: Optional[str] = None):
        p = current()
        if p is not None and not p.is_admin:
            audit(action, target, outcome='denied')
            raise HTTPException(403, 'only admins change the clusters of this server')

    def _conf_path():
        return app.state.config

    @app.post(f'{API}/clusters', tags=['clusters'], dependencies=secured, status_code=201)
    def add_cluster(body: ClusterIn):
        """Add a cluster profile to this server's configuration."""
        from ..clusters import ClusterError, save_cluster
        _admin_only('clusters.add', body.name)
        if not body.name:
            raise HTTPException(422, 'give the cluster a name')
        try:
            saved = save_cluster(body.name, body.fields(), _conf_path(), create=True)
        except ClusterError as e:
            raise HTTPException(409 if 'already' in str(e) else 422, str(e))
        audit('clusters.add', body.name, fields=sorted(saved))
        return {'name': body.name, **saved}

    @app.put(f'{API}/clusters/{{name}}', tags=['clusters'], dependencies=secured)
    def replace_cluster(name: str, body: ClusterIn):
        """Replace a cluster profile (or add it under this name)."""
        from ..clusters import ClusterError, save_cluster
        _admin_only('clusters.replace', name)
        try:
            saved = save_cluster(name, body.fields(), _conf_path())
        except ClusterError as e:
            raise HTTPException(422, str(e))
        audit('clusters.replace', name, fields=sorted(saved))
        return {'name': name, **saved}

    @app.delete(f'{API}/clusters/{{name}}', tags=['clusters'], dependencies=secured,
                status_code=204)
    def remove_cluster(name: str):
        """Remove a cluster profile and the token stored for it."""
        from ..clusters import delete_cluster
        _admin_only('clusters.delete', name)
        if not delete_cluster(name, _conf_path()):
            raise HTTPException(404, f"no cluster '{name}'")
        audit('clusters.delete', name)

    @app.get(f'{API}/me/clusters/{{name}}', tags=['me'], dependencies=secured)
    def my_cluster(name: str):
        """Your own values for a shared cluster profile (team servers)."""
        from ..clusters import ClusterError, my_settings
        try:
            return my_settings(name)
        except ClusterError as e:
            raise HTTPException(409, str(e))

    @app.put(f'{API}/me/clusters/{{name}}', tags=['me'], dependencies=secured)
    def set_my_cluster(name: str, body: MyClusterIn):
        """Set your own work_dir, log_dir, ssh_files or ssh_tunnel for a shared cluster
        profile; they apply to your runs only. Empty values go back to the profile's."""
        from ..clusters import ClusterError, set_my_settings
        try:
            saved = set_my_settings(name, body.model_dump())
            audit('me.clusters.set', name, fields=sorted(saved))
            return saved
        except KeyError:
            raise HTTPException(404, f"no cluster '{name}'")
        except ClusterError as e:
            raise HTTPException(409 if 'team server' in str(e) else 422, str(e))

    @app.post(f'{API}/clusters/test', tags=['clusters'], dependencies=secured)
    def test_new_cluster(body: ClusterIn):
        """Test a cluster before saving it: sign-in, slurmrestd, API version,
        controller, Slurm account, partitions."""
        from ..clusters import ClusterError, test_cluster, validate
        from ..models.config import SlurmCluster
        try:
            profile = SlurmCluster(**{k: v for k, v in validate(body.fields()).items()
                                      if k != 'backend'})
        except ClusterError as e:
            raise HTTPException(422, str(e))
        return test_cluster(body.name or 'new-cluster', profile)

    @app.post(f'{API}/clusters/{{name}}/test', tags=['clusters'], dependencies=secured)
    def test_saved_cluster(name: str):
        """The connection test for a saved cluster, step by step."""
        from ..clusters import test_cluster
        from ..lib.slurmrest import load_profile
        conf = app.state.config
        try:
            profile = load_profile(f'{name}@{conf}' if conf else name)
        except Exception as e:
            raise HTTPException(404, str(e))
        if profile is None:
            raise HTTPException(404, f"no cluster '{name}'")
        return test_cluster(name, profile)

    def _token_target(name: str):
        from ..lib.slurmrest import load_profile
        conf = app.state.config
        try:
            profile = load_profile(f'{name}@{conf}' if conf else name)
        except Exception as e:
            raise HTTPException(404, str(e))
        if profile is None:
            raise HTTPException(404, f"no cluster '{name}'")
        if current() is not None:
            how = {'oidc': 'it uses your sign-in to this server',
                   }.get(getattr(profile, 'auth', None))
            if getattr(profile, 'identity', None) == 'per_user':
                how = f'store your own token with PUT /api/v1/me/credentials/{name}'
            raise HTTPException(409, f"'{name}' on this server: "
                                     f"{how or 'its token is set by the administrators'}")
        return profile

    @app.put(f'{API}/clusters/{{name}}/token', tags=['clusters'], dependencies=secured)
    def store_cluster_token(name: str, body: TokenIn):
        """Keep a Slurm token (auth: token) or a sign-in token (auth: oidc) for a
        cluster, in this computer's keychain. Desktop servers only."""
        from ..clusters import store_token
        from ..lib.credentials import CredentialError
        _token_target(name)
        try:
            out = store_token(name, body.token)
        except CredentialError as e:
            raise HTTPException(422, str(e))
        audit('clusters.token.store', name)
        return out

    @app.delete(f'{API}/clusters/{{name}}/token', tags=['clusters'], dependencies=secured,
                status_code=204)
    def forget_cluster_token(name: str):
        from ..lib.credentials import keychain_delete
        _token_target(name)
        if not keychain_delete(name):
            raise HTTPException(404, f"no token stored for '{name}'")
        audit('clusters.token.delete', name)

    @app.get(f'{API}/clusters/{{name}}/check', tags=['clusters'], dependencies=secured)
    def cluster_check(name: str, config: Optional[str] = None):
        _no_config_override(config)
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
        _no_config_override(config)
        from ..executors import executor_for
        try:
            return [n.to_dict() for n in executor_for(f'{name}@{config}' if config else name)
                    .nodes(partition)]
        except Exception as e:
            raise HTTPException(502, str(e))

    @app.get(f'{API}/clusters/{{name}}/partitions', tags=['clusters'], dependencies=secured)
    def partitions(name: str, config: Optional[str] = None):
        _no_config_override(config)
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
            _cleanup(cleanup)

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
            _cleanup(cleanup)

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

    # ---- the audit log ----

    @app.get(f'{API}/audit', tags=['server'], dependencies=secured)
    def audit_log(since: Optional[str] = None, until: Optional[str] = None,
                  actor: Optional[str] = None, action: Optional[str] = None,
                  limit: int = Query(1000, ge=1, le=100000),
                  format: str = Query('json', pattern='^(json|jsonl)$')):
        """Who did what, newest first: every run submitted, retried or cancelled, every
        cluster, token and credential change, and refused admin calls. Admins only on a
        team server. `since`/`until`: 7d, 12h, an epoch time or a date. `action`: a whole
        action (runs.cancel) or an area (runs). `format=jsonl`: one JSON object per line,
        oldest first, for a SIEM."""
        from ..audit import jsonl, parse_since, query
        p = current()
        if p is not None and not p.is_admin:
            audit('audit.read', outcome='denied')
            raise HTTPException(403, 'only admins read the audit log')
        try:
            rows = query(since=parse_since(since), until=parse_since(until), actor=actor,
                         action=action, limit=limit)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if format == 'jsonl':
            return StreamingResponse(jsonl(rows), media_type='application/x-ndjson')
        return rows

    # ---- runs ----

    refreshed: Dict[str, float] = {}             # run id -> when GET /runs last asked Slurm

    @app.get(f'{API}/runs', tags=['runs'], dependencies=secured)
    def runs(limit: int = 20, refresh: bool = True):
        """
        Recent runs, newest first. Runs still marked running are refreshed from
        their cluster first (at most 10, each at most once per poll interval), so
        a run that finished shows as finished; `refresh=false` skips that.
        """
        p = current()
        owner = p.name if p is not None and not p.is_admin else None
        store = open_store()
        rows = store.list_runs(limit, owner=owner)
        if refresh:
            now = time.time()
            live = [r['run_id'] for r in rows if r['status'] in ('RUNNING', 'UNKNOWN')
                    and now - refreshed.get(r['run_id'], 0) >= poll][:10]
            for run_id in live:
                refreshed[run_id] = now
                try:
                    Run.load(run_id).refresh()
                except Exception:                 # unreachable cluster: keep what's stored
                    pass
            if live:
                rows = store.list_runs(limit, owner=owner)
        for r in rows:
            r['remote'] = bool(r.get('remote'))  # SQLite keeps it as 0/1
        return rows

    def _open_and_submit(m, cleanup=None):
        from ..limits import LimitError
        try:
            m.limits = _limits_for(current())
            m.open()
            if POLICY['multi_user'] and not m.remote:
                # jobs must write as their user on the cluster, never on this server
                raise HTTPException(403, f"cluster '{m.cluster_profile}' isn't a remote profile "
                                         f"(work_dir); a multi-user server only runs remote")
            m.submit()
        except LimitError as e:
            raise HTTPException(403, str(e))
        except CredentialError as e:
            raise HTTPException(403, str(e))
        except (ValueError, RuntimeError, FileNotFoundError) as e:
            raise HTTPException(422, str(e))
        finally:
            _cleanup(cleanup)
        return _summary(_run(m.run_id))

    @app.post(f'{API}/runs', tags=['runs'], dependencies=secured, status_code=201)
    def submit(body: RunIn):
        """Submit a manifest, or part of it (`only`) reusing an earlier run's outputs."""
        m, _, cleanup = _manifest(body, run_id=body.run_id)
        out = _open_and_submit(m, cleanup)
        audit('runs.submit', out['run_id'], manifest=body.path, cluster=out.get('profile'),
              only=body.only or None, partition=body.partition)
        return out

    @app.post(f'{API}/runs/{{run_id}}/retry', tags=['runs'], dependencies=secured,
              status_code=201)
    def retry(run_id: str, body: Optional[RetryIn] = None):
        """A new run of every job that didn't complete and every job after it; completed
        jobs are reused (state REUSED), so nothing finished runs twice."""
        from ..jobs.factory import Manifest
        body = body or RetryIn()
        run = _run(run_id, refresh=True)
        path, cleanup, base = None, None, None
        if body.path or body.yaml is not None:
            path, cleanup, base = _manifest_file(ManifestIn(path=body.path, yaml=body.yaml,
                                                            base_dir=body.base_dir))
        try:
            m = Manifest.retry_of(run, manifest=str(path) if path else None, run_id=body.run_id)
        except FileNotFoundError as e:
            _cleanup(cleanup)
            raise HTTPException(404, f"{e} (or send it as `yaml`)")
        except ValueError as e:              # jobs still pending or running
            _cleanup(cleanup)
            raise HTTPException(409, str(e))
        if base:
            m.base_dir = base
        out = _open_and_submit(m, cleanup)
        audit('runs.retry', out['run_id'], of=run_id)
        return out

    # ---- insights (catena.insights) ----

    def _pipeline(name: str):
        """(store, pipeline key, owner filter) for a pipeline the caller can see."""
        from .. import insights
        p = current()
        owner = p.name if p is not None and not p.is_admin else None
        store = open_store()
        try:
            return store, insights.resolve(store, name, owner=owner), owner
        except LookupError as e:
            raise HTTPException(404, str(e))

    @app.get(f'{API}/pipelines', tags=['insights'], dependencies=secured)
    def pipelines(limit: int = 200):
        """Pipelines with recorded runs, most recently run first. `pipeline` is the key
        the other insights endpoints take (a short `name` works too when unique)."""
        from .. import insights
        p = current()
        owner = p.name if p is not None and not p.is_admin else None
        return [{**r, 'name': insights.display_name(r['pipeline'])}
                for r in open_store().pipelines(owner=owner, limit=limit)]

    @app.get(f'{API}/pipelines/{{pipeline:path}}/insights', tags=['insights'],
             dependencies=secured)
    def pipeline_insights(pipeline: str, window: Optional[int] = None,
                          job: Optional[str] = None):
        """Per job over its recent runs: CPUs, memory and time requested against used,
        queue wait, core-hours, how it ended, and recommendations for the next run."""
        from .. import insights
        store, key, owner = _pipeline(pipeline)
        return insights.pipeline_insights(store, key, owner=owner, window=window, job=job)

    @app.post(f'{API}/pipelines/{{pipeline:path}}/jobs/{{job}}/apply', tags=['insights'],
              dependencies=secured)
    def insights_apply(pipeline: str, job: str, body: Optional[ApplyIn] = None):
        """Keep applying the job's current memory, time and CPU recommendations at every
        submit (in `suggest` mode too) until reset. The manifest isn't changed."""
        from .. import insights
        store, key, owner = _pipeline(pipeline)
        p = current()
        try:
            out = insights.apply_recommendations(store, key, job, owner,
                                                 (body.kinds if body else None),
                                                 by=p.name if p is not None else None)
        except LookupError as e:
            raise HTTPException(409, str(e))
        audit('insights.apply', f'{key}#{job}', overrides=out)
        return {'job': job, 'overrides': out}

    @app.post(f'{API}/pipelines/{{pipeline:path}}/jobs/{{job}}/reset', tags=['insights'],
              dependencies=secured)
    def insights_reset(pipeline: str, job: str):
        """Back to the manifest's own values for the job: forget applied values and any
        pause."""
        from .. import insights
        store, key, owner = _pipeline(pipeline)
        removed = insights.reset(store, key, job, owner)
        audit('insights.reset', f'{key}#{job}')
        return {'job': job, 'reset': removed}

    @app.post(f'{API}/pipelines/{{pipeline:path}}/jobs/{{job}}/resume', tags=['insights'],
              dependencies=secured)
    def insights_resume(pipeline: str, job: str):
        """Turn tuning back on for a job that a failure after a change paused."""
        from .. import insights
        store, key, owner = _pipeline(pipeline)
        p = current()
        insights.resume(store, key, job, owner, by=p.name if p is not None else None)
        audit('insights.resume', f'{key}#{job}')
        return {'job': job, 'paused': False}

    @app.get(f'{API}/runs/{{run_id}}', tags=['runs'], dependencies=secured)
    def run_detail(run_id: str, refresh: bool = True):
        run = _run(run_id, refresh)
        return {'run': _summary(run), 'dag': _dag(run), 'timeline': run.timeline()}

    @app.post(f'{API}/runs/{{run_id}}/cancel', tags=['runs'], dependencies=secured)
    def cancel(run_id: str):
        run = _run(run_id)
        try:
            cancelled = run.cancel()
        except Exception as e:
            audit('runs.cancel', run_id, outcome='failed', error=str(e))
            raise HTTPException(502, f"cancelling run {run_id}: {e}")
        audit('runs.cancel', run_id, jobs=cancelled)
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
             offset: int = 0, task: Optional[int] = None):
        """A job's stdout or stderr; for a job array, one task's (`task`, default the
        first that failed, else the first)."""
        from ..lib.files import FileAccessError
        run = _run(run_id)
        try:
            text = run.job(job).logs(stream, task)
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
        """First rows of a table output. For a remote run the first data files are
        copied over ssh (`ssh_files`, or your own key), up to $CATENA_SAMPLE_MAX_MB
        (default 64) in all."""
        run = _run(run_id)
        if run.record.get('remote'):
            return _remote_preview(run, job, output, rows)
        path = Path(run.record['lux_root']) / run.run_id / job / output
        if not (path / '_lux.json').is_file():
            raise HTTPException(404, f"{job}.{output} isn't sealed yet")
        meta = json.loads((path / '_lux.json').read_text())
        if meta.get('kind') != 'table':
            return {'kind': meta.get('kind'), 'files': meta.get('files'), 'rows': None}
        return _table_preview(str(path), meta, rows)

    def _remote_preview(run, job: str, output: str, rows: int):
        import os
        import tempfile
        from ..lib.files import FileAccessError
        root = f"{run.record['lux_root'].rstrip('/')}/{run.run_id}/{job}/{output}"
        try:
            text = run.files.read(f'{root}/_lux.json')
        except FileAccessError as e:
            raise HTTPException(409, str(e))
        if not text:
            raise HTTPException(404, f"{job}.{output} isn't sealed yet")
        meta = json.loads(text)
        if meta.get('kind') != 'table':
            return {'kind': meta.get('kind'), 'files': meta.get('files'), 'rows': None}
        budget = int(float(os.environ.get('CATENA_SAMPLE_MAX_MB', '64')) * 1024 * 1024)
        with tempfile.TemporaryDirectory(prefix='catena-sample-') as d:
            got, fetched = 0, []
            for i, f in enumerate(meta.get('files') or []):
                name = f['path'] if isinstance(f, dict) else str(f)
                dest = os.path.join(d, f"{i:05d}-{os.path.basename(name)}")
                try:
                    budget -= run.files.fetch(f'{root}/{name}', dest, budget)
                except FileAccessError as e:
                    if not fetched:
                        raise HTTPException(409, str(e))
                    break                                    # enough for a sample
                fetched.append(dest)
                got += _rows_in(dest, meta)
                if got >= rows:
                    break
            if not fetched:
                return {'kind': 'table', 'schema': [], 'rows': [], 'total_rows': meta.get('rows')}
            return {**_table_preview(fetched, meta, rows), 'sampled_files': len(fetched)}

    # ---- live updates ----

    @app.get(f'{API}/runs/{{run_id}}/stream', tags=['live'], dependencies=secured)
    async def stream(request: Request, run_id: str, interval: float = Query(None, ge=0.5),
                     after: int = Query(0, ge=0)):
        """
        Server-sent events while the run is live: `state` (a job changed),
        `event` (any new run event, including the job driver's), `run`
        (summary), then `end`. `event`s carry the event's id: a client that
        reconnects, to this replica or another, sends Last-Event-ID (or `?after=`)
        and gets only the events it missed; `state` and `run` are sent afresh.

        Streams wait between looks without holding a worker thread, and the streams
        of one run share its refresh from the cluster: with 100 streams open, the
        API's threads went to streams asleep and the runs list took 2.4 s, and every
        stream asked the cluster about its run on its own (test plan E6).
        """
        every = interval or poll
        resume = _last_event_id(request, after)
        run = await run_in_threadpool(_run, run_id)

        sent: set = set()

        def look(last_id: int, states: Dict[str, Optional[str]]) -> tuple:
            """One look at the run: what to send, the newest event id, and whether done.

            Events go out in id order, which is what Last-Event-ID resumes from, and
            each once: every look reads all events after the stream's starting point
            and sends those it hasn't, so an event stored late with a lower id (a
            driver's, or another replica's transaction committing after a newer one)
            is still sent. Sending in time order with "newer than the last id sent"
            skipped those."""
            out: List[str] = []
            try:
                _shared_refresh(run, every)
            except Exception as e:
                out.append(_sse('warning', {'message': str(e)}))
            for j in run.jobs:
                if states.get(j.name) != j.state:
                    states[j.name] = j.state
                    out.append(_sse('state', {'job': j.name, 'state': j.state}))
            for e in sorted(run.store.events(run.run_id, after=resume), key=lambda e: e['id']):
                if e['id'] not in sent:
                    sent.add(e['id'])
                    last_id = max(last_id, e['id'])
                    out.append(_sse('event', e, id=e['id']))
            out.append(_sse('run', _summary(run)))
            if run.done:
                out.append(_sse('end', {'status': run.status}))
            return out, last_id, run.done

        async def gen() -> AsyncIterator[str]:
            last_id, states = resume, {}
            while True:
                lines, last_id, done = await run_in_threadpool(look, last_id, states)
                for line in lines:
                    yield line
                if done:
                    return
                await asyncio.sleep(every)

        return StreamingResponse(gen(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache'})

    @app.get(f'{API}/runs/{{run_id}}/jobs/{{job}}/logs/stream', tags=['live'], dependencies=secured)
    async def log_stream(request: Request, run_id: str, job: str,
                         stream: str = Query('out', pattern='^(out|err)$'),
                         interval: float = Query(2.0, ge=0.5), task: Optional[int] = None,
                         after: int = Query(0, ge=0)):
        """Server-sent `log` events with new text until the job ends, then `end`.
        Each `log` event's id is how much of the log has been sent (characters); a
        client that reconnects sends it as Last-Event-ID (or `?after=`) and the log
        carries on from there. Log streams wait in threads of their own, so open logs
        never take the threads the rest of the API answers with."""
        run = await run_in_threadpool(_run, run_id)
        start = _last_event_id(request, after)
        try:
            j = run.job(job)
        except KeyError as e:
            raise HTTPException(404, str(e).strip('"'))
        done = object()

        async def gen() -> AsyncIterator[str]:
            sent = start
            try:
                chunks = j.follow(stream, poll=interval, task=task, start=start)
                while True:
                    chunk = await anyio.to_thread.run_sync(next, chunks, done,
                                                           limiter=_stream_threads())
                    if chunk is done:
                        break
                    sent += len(chunk)
                    yield _sse('log', {'text': chunk}, id=sent)
            except Exception as e:
                yield _sse('warning', {'message': str(e)})
            yield _sse('end', {})

        return StreamingResponse(gen(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache'})

    # ---- code-server sessions ----

    from .sessions import router as sessions_router
    app.include_router(sessions_router, prefix=f'{API}/sessions', dependencies=secured)

    for name, setup in plugins or []:
        setup(app)
        app.state.plugins.append((name, setup))
    POLICY['multi_user'] = bool(app.state.authenticator.multi_user)
    return app


def request_plugins(app) -> List[Any]:
    return getattr(app.state, 'plugins', [])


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
