# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Managing cluster profiles from a program (catena-app's Clusters page, through
`catena serve`), not only by editing conf.yml.

    list_clusters()         every profile, with whether a credential is stored
    save_cluster(name, d)   add or replace a profile (validated first)
    delete_cluster(name)    remove it and its stored token
    test_cluster(name)      the connection test the Clusters page shows, step by step

Writing keeps the other profiles as they are, but rewrites the file: comments
in conf.yml are lost (a copy is kept as conf.yml.bak).

Where profiles live
    conf.yml (default)      one person's catena, or a server with one replica
    the run store           CATENA_CLUSTERS=store: every replica of a team server sees
                            the same profiles, admins change them over the API, and
                            each user can set their own values for USER_FIELDS. On first
                            start conf.yml (if any) is imported once.

A stored profile is the same mapping conf.yml holds, `backend` included, so a later
backend (a catena agent instead of slurmrestd) is one more value, not a new table.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .lib import credentials as creds
from .models.config import CatenaConfig, SlurmCluster

NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
# the fields a cluster can be given over the API (SlurmCluster's, plus backend)
FIELDS = set(SlurmCluster.model_fields) | {'backend'}


#: what each user may set for themselves on a shared profile
USER_FIELDS = ('work_dir', 'log_dir', 'ssh_files', 'ssh_tunnel')


class ClusterError(ValueError):
    pass


# ---------- profiles in the run store ----------

def in_store() -> bool:
    return os.environ.get('CATENA_CLUSTERS', '').strip().lower() == 'store'


def _store():
    from .store import open_store
    store = open_store()
    if store.meta_get('clusters_imported') is None:
        # first start: bring in conf.yml's profiles once (deleting them later sticks)
        conf = config_path()
        for name, fields in (_read(conf).get('clusters') or {}).items() if conf.is_file() else []:
            store.put_cluster(name, fields or {}, by='conf.yml', create=True)
        store.meta_set('clusters_imported', str(conf) if conf.is_file() else '-')
    return store


def _owner() -> Optional[str]:
    from .identity import current
    p = current()
    return p.name if p is not None else None


def stored_config(owner: Optional[str] = None) -> Dict[str, Any]:
    """The profiles in the store as conf.yml's mapping, with `owner`'s own values
    (default: the user catena is acting for) applied."""
    store = _store()
    clusters = store.cluster_rows()
    owner = owner if owner is not None else _owner()
    if owner:
        for name, mine in store.cluster_overrides(owner).items():
            if name in clusters:
                clusters[name] = {**clusters[name],
                                  **{k: v for k, v in mine.items() if k in USER_FIELDS}}
    return {'version': 1.0, 'clusters': clusters}


def my_settings(name: str) -> Dict[str, Any]:
    owner = _owner()
    if not in_store() or owner is None:
        raise ClusterError('your own cluster settings need a team server '
                           '(CATENA_CLUSTERS=store) and a signed-in user')
    return _store().cluster_overrides(owner).get(name, {})


def set_my_settings(name: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """Set (or, with empty values, clear) the signed-in user's own values for a profile."""
    owner = _owner()
    if not in_store() or owner is None:
        raise ClusterError('your own cluster settings need a team server '
                           '(CATENA_CLUSTERS=store) and a signed-in user')
    store = _store()
    if name not in store.cluster_rows():
        raise KeyError(name)
    other = set(fields) - set(USER_FIELDS)
    if other:
        raise ClusterError(f"you can set {', '.join(USER_FIELDS)} for yourself; "
                           f"not {', '.join(sorted(other))}")
    clean = {k: v for k, v in fields.items() if v not in (None, '')}
    # checked as part of the whole profile, so a bad path is refused now, not at run time
    validate({**store.cluster_rows()[name], **clean})
    store.put_cluster_override(name, owner, clean)
    return clean


def config_path(path: Optional[str] = None) -> Path:
    if path:
        return Path(path).expanduser()
    from .store import catena_home
    return catena_home() / 'conf.yml'


def _read(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {'version': 1.0, 'clusters': {}}
    data = yaml.safe_load(path.read_text()) or {}
    data.setdefault('clusters', {})
    if data['clusters'] is None:
        data['clusters'] = {}
    return data


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + '.bak'))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.conf-', suffix='.yml')
    with os.fdopen(fd, 'w') as f:
        yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def validate(fields: Dict[str, Any]) -> Dict[str, Any]:
    """The profile as it will be saved: known fields only, checked by catena's model."""
    unknown = set(fields) - FIELDS
    if unknown:
        raise ClusterError(f"unknown field(s): {', '.join(sorted(unknown))}")
    backend = fields.get('backend') or 'slurm'
    if backend != 'slurm':
        raise ClusterError(f"backend '{backend}' isn't supported yet (slurm only)")
    clean = {k: v for k, v in fields.items() if v not in (None, '') and k != 'backend'}
    try:
        model = SlurmCluster(**clean)
    except Exception as e:                       # pydantic's message names the field
        raise ClusterError(str(e)) from None
    # keep what was given (not every default), in the model's own types
    dumped = model.model_dump()
    return {'backend': 'slurm', **{k: dumped[k] for k in clean}}


def list_clusters(path: Optional[str] = None) -> List[Dict[str, Any]]:
    if in_store() and not path:
        stored = stored_config()['clusters']
        conf = CatenaConfig(**{'clusters': stored})
        mine = _store().cluster_overrides(_owner()) if _owner() else {}
    else:
        conf = CatenaConfig.read(str(config_path(path))) if config_path(path).is_file() else None
        stored = (_read(config_path(path)).get('clusters') or {}) if conf else {}
        mine = None
    out = []
    for name in (conf.cluster_profiles() if conf else []):
        p = conf.get_profile(name)
        # every setting as written, so an editor can show it and PUT it back whole
        # (PUT replaces the profile); then the resolved values on top
        written = {k: v for k, v in (stored.get(name) or {}).items() if k in FIELDS}
        out.append({**written, 'name': name, 'backend': getattr(p, 'backend', 'slurm'),
                    'api_host': getattr(p, 'api_host', None),
                    'api_port': getattr(p, 'api_port', None),
                    'api_proto': getattr(p, 'api_proto', None),
                    'api_version': getattr(p, 'api_version', None),
                    'auth': getattr(p, 'auth', None),
                    'identity': getattr(p, 'identity', None) or 'shared',
                    'ssh_tunnel': getattr(p, 'ssh_tunnel', None),
                    'remote': bool(getattr(p, 'work_dir', None)),
                    'work_dir': getattr(p, 'work_dir', None),
                    'credential': stored_credential(name, p)})
        if mine is not None:
            out[-1]['mine'] = mine.get(name, {})
    return out


def stored_credential(name: str, profile) -> Dict[str, Any]:
    """What sign-in a profile has, without contacting the cluster."""
    auth = getattr(profile, 'auth', None) or 'scontrol'
    if auth == 'scontrol':
        return {'kind': 'scontrol', 'stored': None, 'expires': None}
    token = os.environ.get(creds.env_name(name))
    file = os.environ.get(creds.env_name(name) + '_FILE')
    if not token and file:
        try:
            token = creds.read_secret_file(file, creds.env_name(name) + '_FILE')
        except creds.CredentialError:
            token = None
    token = token or creds.keychain_get(name)
    if not token:
        return {'kind': auth, 'stored': False, 'expires': None}
    try:
        exp = creds.jwt_claims(token).get('exp')
    except creds.CredentialError:
        exp = None
    return {'kind': auth, 'stored': True, 'expires': exp,
            'expired': bool(exp and exp <= time.time())}


def save_cluster(name: str, fields: Dict[str, Any], path: Optional[str] = None,
                 create: bool = False) -> Dict[str, Any]:
    if not NAME.match(name or ''):
        raise ClusterError("a cluster name is letters, digits, '.', '_' and '-' "
                           "(up to 64, starting with a letter or digit)")
    clean = validate(fields)
    if in_store() and not path:
        if not _store().put_cluster(name, clean, by=_owner(), create=create):
            raise ClusterError(f"there is already a cluster named '{name}'")
        creds.reset()
        return clean
    p = config_path(path)
    data = _read(p)
    if create and name in data['clusters']:
        raise ClusterError(f"there is already a cluster named '{name}'")
    data['clusters'][name] = clean
    _write(p, data)
    creds.reset()
    return data['clusters'][name]


def delete_cluster(name: str, path: Optional[str] = None) -> bool:
    if in_store() and not path:
        if not _store().delete_cluster(name):
            return False
        creds.reset()
        return True
    p = config_path(path)
    data = _read(p)
    if name not in data['clusters']:
        return False
    del data['clusters'][name]
    _write(p, data)
    creds.keychain_delete(name)
    return True


def store_token(name: str, token: str) -> Dict[str, Any]:
    """Keep a Slurm token, or a sign-in token for `auth: oidc`, in the keychain."""
    token = token.strip().split('=', 1)[-1]          # also takes a SLURM_JWT=... line
    claims = creds.jwt_claims(token)
    if claims.get('exp') and claims['exp'] <= time.time():
        raise creds.CredentialError('that token has already expired')
    creds.keychain_set(name, token)
    return {'stored': True, 'expires': claims.get('exp')}


# ---------- the connection test ----------

def _step(steps, name: str, ok: Optional[bool], detail: str) -> Optional[bool]:
    steps.append({'step': name, 'ok': ok, 'detail': detail})
    return ok


def test_cluster(name: str, profile) -> Dict[str, Any]:
    """Every check the Clusters page shows, in order. A step's `ok` is True, False,
    or None (couldn't tell); the test stops at the first failure that blocks the next."""
    import requests
    from .lib.slurmrest import SlurmREST, explain, read_json, served_versions

    steps: List[Dict[str, Any]] = []
    out: Dict[str, Any] = {'ok': False, 'steps': steps, 'suggested_version': None,
                           'user': None, 'partitions': []}
    client = SlurmREST(name, profile_obj=profile)
    kw = client.endpoint.request_kwargs()

    try:
        cred = client.credentials.credential()
    except Exception as e:
        _step(steps, 'Sign-in', False, str(e))
        return out
    expires = (f", expires {time.strftime('%d %b %H:%M', time.localtime(cred.expires_at))}"
               if cred.expires_at else '')
    out['user'] = cred.user
    _step(steps, 'Sign-in', True, f'{cred.source} as {cred.user}{expires}')

    try:
        spec = requests.get(f'{client.endpoint.root()}/openapi/v3',
                            headers=client.headers(), **kw)
        versions = served_versions(read_json(spec, profile.api_version))
    except Exception as e:
        _step(steps, 'Reach slurmrestd', False, explain(e))
        return out
    _step(steps, 'Reach slurmrestd', True, client.endpoint.describe())

    wanted = str(profile.api_version)
    if wanted not in versions:
        out['suggested_version'] = versions[0] if versions else None
        _step(steps, 'API version', False,
              f"v{wanted} isn't served (served: {', '.join(versions) or 'none'})"
              + (f'; use {versions[0]}' if versions else ''))
        return out
    _step(steps, 'API version', True, f'v{wanted} (served: {", ".join(versions)})')

    try:
        ping = requests.get(f'{client.base}/ping', headers=client.headers(), **kw)
        pings = read_json(ping, profile.api_version).get('pings') or []
        hosts = ', '.join(p.get('hostname') or '?' for p in pings)
        if not _step(steps, 'Controller', bool(pings), hosts or 'no controller answered'):
            return out
    except Exception as e:
        _step(steps, 'Controller', False, explain(e))
        return out

    creds._user_checks.pop((name, cred.user), None)      # a test always asks afresh
    base = creds._shared_provider(name, profile) if getattr(profile, 'auth', None) != 'oidc' \
        else client.credentials
    exists = creds.slurm_user_exists(name, profile, base, cred.user)
    _step(steps, 'Slurm account', exists,
          {True: f'{cred.user} exists', False: f"no Slurm account '{cred.user}'",
           None: "can't check (no accounting on this cluster)"}[exists])
    if exists is False:
        return out

    try:
        r = requests.get(f'{client.base}/partitions', headers=client.headers(), **kw)
        parts = [p.get('name') for p in read_json(r, profile.api_version).get('partitions', [])]
        out['partitions'] = parts
        _step(steps, 'Partitions', bool(parts), ', '.join(parts) or 'none visible')
    except Exception as e:
        _step(steps, 'Partitions', None, explain(e))

    out['ok'] = all(s['ok'] is not False for s in steps)
    return out
