# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Credential providers: how catena gets the Slurm JWT for a cluster profile.

Each cluster profile names one provider with `auth:` (default `scontrol`):

  scontrol  catena runs where `scontrol` works (a login node, the test
            cluster) and asks Slurm for a fresh token. Renewed before it expires.
  token     a pre-issued JWT, for catena running anywhere else (a laptop, the
            desktop app). Looked up, in order:
              1. $CATENA_TOKEN_<PROFILE>   (profile upper-cased, '-' -> '_')
              2. the file $CATENA_TOKEN_<PROFILE>_FILE names: a mounted secret
                 (Kubernetes, Azure Key Vault CSI, a Vault Agent sidecar). Read
                 again whenever the file changes and as the token nears expiry,
                 so whatever renews the file renews catena's token too
              3. the OS keychain (macOS Keychain, Windows Credential Manager,
                 Secret Service on Linux), stored by `catena login <profile>`
              4. $SLURM_JWT                (what `scontrol token` prints)

Providers are shared per profile, so every job of a run uses one token and
`scontrol` runs once rather than once per job. The token is never logged.
"""
from __future__ import annotations

import base64
import getpass
import json
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

from loguru import logger

KEYCHAIN_SERVICE = 'catena'
RENEW_MARGIN = 60          # seconds before expiry a token counts as expired


class CredentialError(RuntimeError):
    """No usable credential for a cluster profile."""


@dataclass(frozen=True)
class Credential:
    user: str                       # the Slurm user name sent with the token
    token: str
    expires_at: Optional[float]     # epoch seconds, None if unknown
    source: str                     # where it came from, for messages

    def expired(self, now: Optional[float] = None) -> bool:
        if self.expires_at is None:
            return False
        return (now or time.time()) >= self.expires_at - RENEW_MARGIN

    def headers(self) -> Dict[str, str]:
        return {'Content-Type': 'application/json',
                'X-SLURM-USER-NAME': self.user,
                'X-SLURM-USER-TOKEN': self.token}


def jwt_claims(token: str) -> dict:
    """The claims of a JWT, without verifying it (slurmrestd does that)."""
    try:
        payload = token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        raise CredentialError("that doesn't look like a Slurm JWT "
                              "(expected three dot-separated parts)") from None


def local_user() -> str:
    """The user running catena (works on Windows too, unlike pwd)."""
    return getpass.getuser()


def env_name(profile: str) -> str:
    return 'CATENA_TOKEN_' + profile.upper().replace('-', '_').replace('.', '_')


def read_secret_file(path: str, what: str) -> str:
    """The contents of a mounted secret file, without surrounding whitespace. Errors
    name the file and the variable, never the contents."""
    try:
        with open(os.path.expanduser(path), encoding='utf-8') as f:
            value = f.read().strip()
    except OSError as e:
        raise CredentialError(f"can't read {what} ({path}): {e.strerror}") from None
    if not value:
        raise CredentialError(f"{what} ({path}) is empty")
    return value


# ---------- providers ----------

class CredentialProvider:
    """Gives a Credential for one cluster profile, renewing it if it can."""
    kind = 'base'

    def __init__(self, profile: str, user: Optional[str] = None):
        self.profile = profile
        self.user = user
        self._cred: Optional[Credential] = None

    def credential(self) -> Credential:
        if self._cred is None or self._cred.expired():
            self._cred = self._fetch()
        return self._cred

    def headers(self) -> Dict[str, str]:
        return self.credential().headers()

    def describe(self) -> str:
        return self.kind

    def _fetch(self) -> Credential:     # pragma: no cover - abstract
        raise NotImplementedError


class ScontrolProvider(CredentialProvider):
    """`scontrol token lifespan=N`, renewed shortly before it expires."""
    kind = 'scontrol'

    def __init__(self, profile: str, user: Optional[str] = None, lifespan: int = 7200):
        super().__init__(profile, user)
        self.lifespan = int(lifespan)

    def _fetch(self) -> Credential:
        try:
            out = subprocess.run(['scontrol', 'token', f'lifespan={self.lifespan}'],
                                 capture_output=True, text=True, check=True)
        except FileNotFoundError:
            raise CredentialError(
                f"profile '{self.profile}' uses auth: scontrol, but scontrol isn't "
                f"installed here. Off the cluster, use auth: token and "
                f"`catena login {self.profile}`.") from None
        except subprocess.CalledProcessError as e:
            raise CredentialError(f"scontrol token failed: {e.stderr.strip() or e}") from None
        token = out.stdout.strip().split('=', 1)[-1]
        logger.debug(f"new Slurm JWT from scontrol, valid {self.lifespan}s")
        return Credential(user=self.user or local_user(), token=token,
                          expires_at=time.time() + self.lifespan, source='scontrol')

    def describe(self) -> str:
        return f'scontrol (tokens valid {self.lifespan}s)'


class TokenProvider(CredentialProvider):
    """A pre-issued JWT from the environment or the OS keychain."""
    kind = 'token'

    def __init__(self, profile: str, user: Optional[str] = None):
        super().__init__(profile, user)
        self._file_mtime: Optional[float] = None    # of the token file last read

    def _token_file(self) -> Optional[str]:
        return os.environ.get(env_name(self.profile) + '_FILE') or None

    def _lookup(self) -> Tuple[Optional[str], str]:
        name = env_name(self.profile)
        if os.environ.get(name):
            return os.environ[name], f'${name}'
        path = self._token_file()
        if path:
            token = read_secret_file(path, f'${name}_FILE')
            try:
                self._file_mtime = os.stat(os.path.expanduser(path)).st_mtime
            except OSError:
                self._file_mtime = None
            return token, f'${name}_FILE'
        token = keychain_get(self.profile)
        if token:
            return token, 'keychain'
        if os.environ.get('SLURM_JWT'):
            return os.environ['SLURM_JWT'], '$SLURM_JWT'
        return None, ''

    def _fetch(self) -> Credential:
        token, source = self._lookup()
        if not token:
            raise CredentialError(
                f"no token for profile '{self.profile}'. Run `catena login "
                f"{self.profile}`, or set {env_name(self.profile)}.")
        claims = jwt_claims(token)
        exp = claims.get('exp')
        cred = Credential(user=self.user or claims.get('sun') or local_user(),
                          token=token, expires_at=float(exp) if exp else None,
                          source=source)
        if cred.expires_at is not None and time.time() >= cred.expires_at:
            raise CredentialError(
                f"the token for '{self.profile}' ({source}) expired at "
                f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(cred.expires_at))}. "
                f"Get a new one and run `catena login {self.profile}`.")
        return cred

    def _file_changed(self) -> bool:
        """Whether the token file was rewritten since it was read (one stat per call:
        cheap, and a renewed secret is picked up at the next request)."""
        path = self._token_file()
        if not path or self._cred is None or not self._cred.source.endswith('_FILE'):
            return False
        try:
            return os.stat(os.path.expanduser(path)).st_mtime != self._file_mtime
        except OSError:
            return False          # gone for a moment (a secret being swapped): keep it

    def credential(self) -> Credential:
        now = time.time()
        stale = self._cred is not None and self._cred.expires_at is not None and (
            now >= self._cred.expires_at
            # from a file: read again shortly before expiry, by when a sidecar or
            # the secret store should have put a fresh token there
            or (self._cred.source.endswith('_FILE')
                and now >= self._cred.expires_at - RENEW_MARGIN))
        if self._cred is None or stale or self._file_changed():
            try:
                self._cred = self._fetch()
            except CredentialError:
                # the file still holds the old token near expiry: use it while it works
                if self._cred is not None and self._cred.expires_at is not None \
                        and now < self._cred.expires_at:
                    return self._cred
                raise
        return self._cred

    def describe(self) -> str:
        return 'token'


USER_CHECK_TTL = 600                 # seconds a "this Slurm account exists" answer is kept
_user_checks: Dict[Tuple[str, str], Tuple[float, Optional[bool]]] = {}


def slurm_user_exists(profile_name: str, profile, base: "CredentialProvider",
                      name: str) -> Optional[bool]:
    """Whether Slurm's accounting knows the user `name` (True/False), or None when the
    cluster can't tell (no slurmdbd behind slurmrestd). Asked with the operator token;
    answers are kept for a few minutes."""
    import requests
    from .connection import Endpoint
    key = (profile_name, name)
    hit = _user_checks.get(key)
    if hit is not None and time.time() - hit[0] < USER_CHECK_TTL:
        return hit[1]
    endpoint = Endpoint(profile_name, profile)
    version = getattr(profile, 'api_version', None) or '0.0.40'
    url = f"{endpoint.root()}/slurmdb/v{version}/user/{name}"
    try:
        r = requests.get(url, headers=base.credential().headers(), **endpoint.request_kwargs())
    except requests.RequestException as e:
        logger.debug(f"can't check Slurm user {name} on {profile_name}: {e}")
        return None
    if r.status_code in (404, 501):            # no accounting plugin in slurmrestd
        answer: Optional[bool] = None
    else:
        try:
            body = r.json()
        except ValueError:
            body = {}
        users = body.get('users')
        answer = None if users is None else any(u.get('name') == name for u in users)
    _user_checks[key] = (time.time(), answer)
    return answer


class ImpersonatingProvider(CredentialProvider):
    """`identity: impersonate`: the profile's own (operator) token, sent with the
    signed-in user's Slurm name, so slurmrestd runs the request as that user.

    Slurm accepts a job for a user name it doesn't know and runs it as `nobody`, so
    the account is checked first (profile `verify_user`: `auto` checks when the
    cluster has accounting, `always` refuses when it can't check, `never`)."""
    kind = 'impersonate'

    def __init__(self, base: CredentialProvider, user: str, profile=None):
        super().__init__(base.profile, user=user)
        self.base = base
        self.profile_obj = profile
        self._verified = False

    def verify(self) -> None:
        mode = getattr(self.profile_obj, 'verify_user', None) or 'auto'
        if self._verified or mode == 'never' or self.profile_obj is None:
            return
        exists = slurm_user_exists(self.profile, self.profile_obj, self.base, self.user)
        if exists is False:
            raise CredentialError(
                f"there is no Slurm account '{self.user}' on '{self.profile}': ask the "
                f"cluster's administrators to add it (sacctmgr add user), or fix the user's "
                f"Slurm name in the identity provider")
        if exists is None and mode == 'always':
            raise CredentialError(
                f"can't check that the Slurm account '{self.user}' exists on "
                f"'{self.profile}' (no accounting API); refusing because verify_user is "
                f"'always'")
        self._verified = True

    def credential(self) -> Credential:
        self.verify()
        cred = self.base.credential()
        return Credential(user=self.user, token=cred.token, expires_at=cred.expires_at,
                          source=f'{cred.source}, as {self.user}')

    def describe(self) -> str:
        return f'{self.base.describe()} as {self.user}'


class VaultProvider(CredentialProvider):
    """`identity: per_user`: the signed-in user's own token from the server's vault."""
    kind = 'per_user'

    def __init__(self, profile: str, principal):
        super().__init__(profile, user=principal.unix_name)
        self.principal = principal

    def _fetch(self) -> Credential:
        from ..identity import vault
        store = vault()
        if store is None:
            raise CredentialError(f"profile '{self.profile}' uses identity: per_user, but this "
                                  f"server has no credential vault (an enterprise feature)")
        token = store.get_token(self.principal, self.profile)
        if not token:
            raise CredentialError(
                f"no Slurm token stored for {self.principal.name} on '{self.profile}'. "
                f"Add yours: PUT /api/v1/me/credentials/{self.profile}")
        claims = jwt_claims(token)
        exp = claims.get('exp')
        cred = Credential(user=self.user, token=token,
                          expires_at=float(exp) if exp else None, source='vault')
        if cred.expires_at is not None and time.time() >= cred.expires_at:
            raise CredentialError(f"your stored Slurm token for '{self.profile}' has expired; "
                                  f"store a new one")
        return cred

    def credential(self) -> Credential:
        # always ask the vault: the user may have replaced their token
        return self._fetch()


class OidcProvider(TokenProvider):
    """`auth: oidc`: the organisation's single sign-on token, sent to a slurmrestd
    that trusts the same identity provider (Slurm auth/jwt with `jwks=` and
    `userclaimfield=`). Slurm checks the token itself; no Slurm token is needed.

    The token is the signed-in user's own (a multi-user catena serve), else one
    the app stored for this cluster (`PUT /clusters/{name}/token`, the keychain)
    or $CATENA_TOKEN_<PROFILE>. Sign-in tokens are short-lived: the app renews
    them and stores the new one."""
    kind = 'oidc'

    def __init__(self, profile: str, user: Optional[str] = None,
                 claim: str = 'preferred_username', principal=None):
        super().__init__(profile, user)
        self.claim = claim or 'preferred_username'
        self.principal = principal

    def _lookup(self) -> Tuple[Optional[str], str]:
        if self.principal is not None and getattr(self.principal, 'token', None):
            return self.principal.token, 'your sign-in'
        name = env_name(self.profile)
        if os.environ.get(name):
            return os.environ[name], f'${name}'
        token = keychain_get(self.profile)
        return (token, 'keychain') if token else (None, '')

    def _fetch(self) -> Credential:
        token, source = self._lookup()
        if not token:
            raise CredentialError(
                f"not signed in to '{self.profile}': sign in with your organisation "
                f"account in catena-app, or set {env_name(self.profile)}")
        claims = jwt_claims(token)
        name = self.user or claims.get(self.claim) or claims.get('sub')
        if not name:
            raise CredentialError(f"the sign-in token for '{self.profile}' has no "
                                  f"'{self.claim}' claim (set oidc_user_claim)")
        exp = claims.get('exp')
        cred = Credential(user=str(name).split('@')[0], token=token,
                          expires_at=float(exp) if exp else None, source=source)
        if cred.expires_at is not None and time.time() >= cred.expires_at:
            raise CredentialError(f"your sign-in for '{self.profile}' has expired: "
                                  f"sign in again")
        return cred

    def credential(self) -> Credential:
        # sign-in tokens are replaced often: always look again
        return self._fetch()

    def describe(self) -> str:
        return 'organisation sign-in (OIDC)'


PROVIDERS: Dict[str, Callable[..., CredentialProvider]] = {
    'scontrol': ScontrolProvider,
    'token': TokenProvider,
    'oidc': OidcProvider,
}

_shared: Dict[Tuple, CredentialProvider] = {}


def provider_for(profile_name: str, profile) -> CredentialProvider:
    """The provider for a loaded cluster profile, for whoever catena is acting for.

    Single-user catena (no principal) and `identity: shared` profiles share one
    provider per profile; with a signed-in principal, `impersonate` and `per_user`
    profiles give that principal's identity."""
    from ..identity import current
    principal = current()
    mode = getattr(profile, 'identity', None) or 'shared'
    if getattr(profile, 'auth', None) == 'oidc':
        # each user's own sign-in: never shared, never impersonated
        return OidcProvider(profile_name, user=getattr(profile, 'user', None),
                            claim=getattr(profile, 'oidc_user_claim', None),
                            principal=principal)
    if principal is not None and mode == 'per_user':
        return VaultProvider(profile_name, principal)
    base = _shared_provider(profile_name, profile)
    if principal is not None and mode == 'impersonate':
        return ImpersonatingProvider(base, principal.unix_name, profile)
    return base


def _shared_provider(profile_name: str, profile) -> CredentialProvider:
    kind = getattr(profile, 'auth', None) or 'scontrol'
    user = getattr(profile, 'user', None)
    lifespan = getattr(profile, 'token_lifespan', None) or 7200
    key = (profile_name, kind, user, lifespan)
    if key not in _shared:
        if kind not in PROVIDERS:
            raise CredentialError(f"profile '{profile_name}': unknown auth '{kind}' "
                                  f"(use one of: {', '.join(PROVIDERS)})")
        kwargs = {'lifespan': lifespan} if kind == 'scontrol' else {}
        _shared[key] = PROVIDERS[kind](profile_name, user=user, **kwargs)
    return _shared[key]


def reset() -> None:
    """Forget cached providers, tokens and user checks (tests, `catena login`)."""
    _shared.clear()
    _user_checks.clear()


# ---------- OS keychain ----------

def _keyring():
    try:
        import keyring
        return keyring
    except ImportError:                                       # pragma: no cover
        raise CredentialError("the keyring package is missing: pip install keyring") from None


def keychain_get(profile: str) -> Optional[str]:
    try:
        return _keyring().get_password(KEYCHAIN_SERVICE, profile)
    except CredentialError:
        raise
    except Exception as e:      # no keychain backend (headless Linux, CI)
        logger.debug(f"keychain unavailable: {e}")
        return None


def keychain_set(profile: str, token: str) -> None:
    try:
        _keyring().set_password(KEYCHAIN_SERVICE, profile, token)
    except CredentialError:
        raise
    except Exception as e:
        raise CredentialError(
            f"couldn't save to the OS keychain ({e}). Set {env_name(profile)} "
            f"instead.") from None
    reset()


def keychain_delete(profile: str) -> bool:
    try:
        _keyring().delete_password(KEYCHAIN_SERVICE, profile)
        return True
    except Exception:
        return False
    finally:
        reset()
