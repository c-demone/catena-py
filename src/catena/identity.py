# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Who catena is acting for.

On your own machine that is always you. Behind a multi-user `catena serve`
(the enterprise edition) every request carries a signed-in user, and catena has
to submit that user's jobs, show that user's runs, and use that user's Slurm
identity. This module is the small, edition-neutral part of that:

  Principal        a signed-in user: name, Slurm user name, roles
  acting_as()      make a principal the current one for a block of code
  current()        the current principal, or None (single-user catena)
  Authenticator    turns an HTTP request into a Principal (plug-in point)
  CredentialVault  stores each user's own Slurm token (plug-in point)

How a cluster maps the principal to Slurm is the profile's `identity`:

  shared       every job runs with the profile's own token (the default; what
               single-user catena always does)
  impersonate  the profile holds a token for a Slurm operator (SlurmUser or
               root) and catena sends the principal's Slurm user name with it,
               so jobs run as that user. No per-user tokens to manage.
  per_user     each user stores their own Slurm token in the vault; catena
               never holds a privileged token.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterator, Optional

IDENTITY_MODES = ('shared', 'impersonate', 'per_user')
ADMIN = 'admin'


@dataclass(frozen=True)
class Principal:
    name: str                               # stable user name (from the identity provider)
    slurm_user: Optional[str] = None        # Slurm/Unix user name; default: name
    display_name: Optional[str] = None
    email: Optional[str] = None
    roles: FrozenSet[str] = frozenset()
    claims: Dict[str, Any] = field(default_factory=dict, compare=False, hash=False)
    # the identity provider's access token the user signed in with, for clusters
    # whose slurmrestd trusts the same provider (`auth: oidc`); never shown
    token: Optional[str] = field(default=None, repr=False, compare=False, hash=False)

    @property
    def unix_name(self) -> str:
        return self.slurm_user or self.name

    @property
    def is_admin(self) -> bool:
        return ADMIN in self.roles

    def to_dict(self) -> Dict[str, Any]:
        return {'name': self.name, 'slurm_user': self.unix_name,
                'display_name': self.display_name or self.name, 'email': self.email,
                'roles': sorted(self.roles)}


_current: contextvars.ContextVar[Optional[Principal]] = contextvars.ContextVar(
    'catena_principal', default=None)


def current() -> Optional[Principal]:
    """The principal catena is acting for; None when catena runs for one local user."""
    return _current.get()


@contextmanager
def acting_as(principal: Optional[Principal]) -> Iterator[Optional[Principal]]:
    token = _current.set(principal)
    try:
        yield principal
    finally:
        _current.reset(token)


def can_see(owner: Optional[str]) -> bool:
    """Whether the current principal may see a run owned by `owner`.

    Single-user catena (no principal) and admins see everything; runs from before
    v0.6.0 have no owner and are visible to admins only in multi-user setups."""
    p = current()
    if p is None or p.is_admin:
        return True
    return owner == p.name


def set_current(principal: Optional[Principal]) -> None:
    """Make `principal` current for the rest of this task (catena serve's auth step)."""
    _current.set(principal)


def expand_user(path: Optional[str]) -> Optional[str]:
    """`{user}` in a profile path (work_dir, log_dir) becomes the Slurm user catena is
    acting for, so each user of a multi-user server gets their own folder:
    `work_dir: /home/{user}/catena`. Single-user catena uses the local user."""
    if not path or '{user}' not in path:
        return path
    p = current()
    if p is not None:
        name = p.unix_name
    else:
        from .lib.credentials import local_user
        name = local_user()
    return path.replace('{user}', name)


def profile_path(profile, key: str) -> Optional[str]:
    return expand_user(getattr(profile, key, None) if profile is not None else None)


# ---------- plug-in points ----------

class AuthenticationError(Exception):
    """The request has no valid credentials (HTTP 401)."""


class Authenticator:
    """Turns a request into a Principal. `catena serve` calls it for every API request
    except the health check and the API docs.

    `request` is a Starlette request; raise AuthenticationError to answer 401."""

    #: whether more than one person uses this server (runs are then filtered by owner)
    multi_user = False

    def authenticate(self, request) -> Optional[Principal]:   # pragma: no cover - abstract
        raise NotImplementedError

    def describe(self) -> Dict[str, Any]:
        """What clients need to know to sign in (served at /api/v1/auth)."""
        return {'kind': 'none'}

    def principal_for(self, name: str) -> Optional[Principal]:
        """A known user by name, for work done on their behalf with nobody signed in
        (the run watcher refreshing their runs). None: not known; catena then acts as
        no one, which only works for clusters with a shared identity."""
        return None


class CredentialVault:
    """Keeps each user's own Slurm token for `identity: per_user` clusters."""

    def get_token(self, principal: Principal, cluster: str) -> Optional[str]:   # pragma: no cover
        raise NotImplementedError

    def set_token(self, principal: Principal, cluster: str, token: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def delete_token(self, principal: Principal, cluster: str) -> bool:     # pragma: no cover
        raise NotImplementedError


_vault: Optional[CredentialVault] = None


def set_vault(vault: Optional[CredentialVault]) -> None:
    global _vault
    _vault = vault


def vault() -> Optional[CredentialVault]:
    return _vault
