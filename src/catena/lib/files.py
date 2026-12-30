# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Reading files that live on the cluster (job logs, driver events).

slurmrestd doesn't serve files, so catena reads them the way you would:
directly when it shares the cluster's filesystem, or over ssh for a remote
profile with `ssh_files` (or `ssh_tunnel`) set. Read-only, never writes.

On a team server, each user can have their own ssh key for a cluster (made by the
server, kept in the credential vault, its public half added by the user to their
~/.ssh/authorized_keys). A run's files are then read with its owner's key, as the
owner, so the cluster's own file permissions decide what can be read. Without a
key, the server's own ssh setup is used, as on a single-user server.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional


class FileAccessError(RuntimeError):
    """A file on the cluster can't be read from here."""


class Files:
    where = 'here'

    def read(self, path: str) -> Optional[str]:
        """The file's text, or None if it doesn't exist."""
        raise NotImplementedError

    def list(self, folder: str, suffix: str = '') -> List[str]:
        raise NotImplementedError

    def fetch(self, path: str, dest: str, max_bytes: int) -> int:
        """Copy a (binary) file to `dest` here, refusing files over `max_bytes`."""
        raise NotImplementedError

    def follow(self, path: str, poll: float = 1.0, stop=None, start: int = 0) -> Iterator[str]:
        """Yield the file's text as it grows (like tail -f) until stop() is true,
        from character `start` (to resume where an earlier follow stopped)."""
        sent = max(0, start)
        while True:
            text = self.read(path) or ''
            if len(text) > sent:
                yield text[sent:]
                sent = len(text)
            if stop is not None and stop():
                text = self.read(path) or ''
                if len(text) > sent:
                    yield text[sent:]
                return
            time.sleep(poll)


class LocalFiles(Files):
    where = 'local filesystem'

    def read(self, path: str) -> Optional[str]:
        p = Path(path)
        return p.read_text(errors='replace') if p.is_file() else None

    def list(self, folder: str, suffix: str = '') -> List[str]:
        p = Path(folder)
        return sorted(str(f) for f in p.glob(f'*{suffix}')) if p.is_dir() else []

    def fetch(self, path: str, dest: str, max_bytes: int) -> int:
        import shutil
        p = Path(path)
        if not p.is_file():
            raise FileAccessError(f"{path} isn't there")
        n = p.stat().st_size
        if n > max_bytes:
            raise FileAccessError(f"{path} is {n / 1024 / 1024:.0f} MB, over the "
                                  f"{max_bytes / 1024 / 1024:.0f} MB fetch limit")
        shutil.copyfile(p, dest)
        return n


class SshFiles(Files):

    def __init__(self, target: str, key: Optional[str] = None, owner: Optional[str] = None):
        self.target = target
        self.where = f'ssh {target}' + (f" with {owner}'s key" if key else '')
        self._key = key
        self._key_file: Optional[str] = None

    def _identity(self) -> List[str]:
        if not self._key:
            return []
        if self._key_file is None:
            fd, path = tempfile.mkstemp(prefix='catena-ssh-')
            with os.fdopen(fd, 'w') as f:           # mkstemp: readable by this user only
                f.write(self._key if self._key.endswith('\n') else self._key + '\n')
            self._key_file = path
        return ['-i', self._key_file, '-o', 'IdentitiesOnly=yes']

    def __del__(self):
        if getattr(self, '_key_file', None):
            try:
                os.unlink(self._key_file)
            except OSError:
                pass

    def _run(self, command: str) -> subprocess.CompletedProcess:
        cmd = (['ssh', '-o', 'BatchMode=yes'] + self._identity()
               + shlex.split(self.target) + [command])
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except FileNotFoundError:
            raise FileAccessError("no `ssh` command found") from None
        except subprocess.TimeoutExpired:
            raise FileAccessError(f"ssh {self.target} didn't answer within 60 s") from None

    def read(self, path: str) -> Optional[str]:
        out = self._run(f"cat -- {shlex.quote(path)} 2>/dev/null || echo __CATENA_MISSING__")
        if out.returncode == 255:
            raise FileAccessError(f"ssh {self.target} failed: {out.stderr.strip()}")
        return None if out.stdout.rstrip().endswith('__CATENA_MISSING__') else out.stdout

    def fetch(self, path: str, dest: str, max_bytes: int) -> int:
        q = shlex.quote(path)
        # the size first, so a big file is refused before any of it is sent
        size = self._run(f"stat -c %s -- {q} 2>/dev/null || wc -c < {q}")
        if size.returncode == 255:
            raise FileAccessError(f"ssh {self.target} failed: {size.stderr.strip()}")
        try:
            n = int(size.stdout.split()[0])
        except (ValueError, IndexError):
            raise FileAccessError(f"{path} isn't there") from None
        if n > max_bytes:
            raise FileAccessError(f"{path} is {n / 1024 / 1024:.0f} MB, over the "
                                  f"{max_bytes / 1024 / 1024:.0f} MB fetch limit")
        cmd = (['ssh', '-o', 'BatchMode=yes'] + self._identity()
               + shlex.split(self.target) + [f"cat -- {q}"])
        with open(dest, 'wb') as f:
            r = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, timeout=600)
        if r.returncode != 0:
            raise FileAccessError(f"ssh {self.target}: copying {path} failed: "
                                  f"{r.stderr.decode(errors='replace').strip()}")
        return n

    def list(self, folder: str, suffix: str = '') -> List[str]:
        out = self._run(f"ls -1 -- {shlex.quote(folder)} 2>/dev/null")
        if out.returncode == 255:
            raise FileAccessError(f"ssh {self.target} failed: {out.stderr.strip()}")
        return sorted(f"{folder.rstrip('/')}/{n}" for n in out.stdout.split()
                      if n.endswith(suffix))


class NoFiles(Files):

    def __init__(self, profile: str):
        self.profile = profile
        self.where = 'nowhere'

    def _refuse(self, path: str):
        raise FileAccessError(
            f"{path} is on the cluster. To read it from here, set ssh_files "
            f"(e.g. you@login-node) in the '{self.profile}' profile, or read it on "
            f"the cluster.")

    def read(self, path: str) -> Optional[str]:
        self._refuse(path)

    def fetch(self, path: str, dest: str, max_bytes: int) -> int:
        self._refuse(path)

    def list(self, folder: str, suffix: str = '') -> List[str]:
        self._refuse(folder)


def files_for(profile_name: str, profile, remote: bool, owner: Optional[str] = None) -> Files:
    """How to read cluster files for a run made with this profile, by `owner`."""
    if not remote:
        return LocalFiles()
    target = getattr(profile, 'ssh_files', None) or getattr(profile, 'ssh_tunnel', None)
    key = user_key(owner, profile_name) if owner else None
    if key:
        target = _owner_target(profile_name, owner) or target
    if not target:
        return NoFiles(profile_name)
    return SshFiles(_expand_user(target, owner), key=key, owner=owner)


# ---------- each user's own ssh key (team servers) ----------

def _vault_name(cluster: str) -> str:
    return f"{cluster}#ssh"


def user_key(owner: str, cluster: str) -> Optional[str]:
    """`owner`'s private key for reading files on `cluster`, if they have one."""
    from ..identity import Principal, vault
    v = vault()
    if v is None:
        return None
    try:
        return v.get_token(Principal(owner), _vault_name(cluster))
    except Exception:
        return None


def _owner_target(cluster: str, owner: str) -> Optional[str]:
    """The owner's own ssh_files for a shared profile (CATENA_CLUSTERS=store)."""
    from ..clusters import in_store, stored_config
    if not in_store():
        return None
    mine = stored_config(owner=owner)['clusters'].get(cluster) or {}
    return mine.get('ssh_files') or mine.get('ssh_tunnel')


def _expand_user(target: str, owner: Optional[str]) -> str:
    """`{user}` in ssh_files (`{user}@login`) is the run owner's cluster account."""
    if '{user}' not in target:
        return target
    from ..identity import current, expand_user
    p = current()
    if owner and (p is None or p.name != owner):
        return target.replace('{user}', owner)
    return expand_user(target)


def new_key(comment: str) -> Dict[str, str]:
    """A new ed25519 key pair: {'private': OpenSSH private key, 'public': one line}.
    With the `cryptography` package (catena Enterprise has it), else `ssh-keygen`."""
    try:
        from cryptography.hazmat.primitives import serialization as s
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        return _keygen(comment)
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH,
                                s.NoEncryption()).decode()
    public = key.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode()
    return {'private': private, 'public': f"{public} {comment}"}


def _keygen(comment: str) -> Dict[str, str]:
    with tempfile.TemporaryDirectory(prefix='catena-keygen-') as d:
        path = os.path.join(d, 'key')
        try:
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', comment,
                            '-f', path], check=True, capture_output=True, timeout=30)
        except FileNotFoundError:
            raise FileAccessError("no `ssh-keygen` command on the server") from None
        except subprocess.CalledProcessError as e:
            raise FileAccessError(f"ssh-keygen failed: {e.stderr.decode().strip()}") from None
        with open(path) as f:
            private = f.read()
        with open(path + '.pub') as f:
            public = f.read().strip()
    return {'private': private, 'public': public}


def public_key(private: str) -> str:
    """The public half of a stored private key."""
    try:
        from cryptography.hazmat.primitives import serialization as s
    except ImportError:
        pass
    else:
        key = s.load_ssh_private_key(private.encode(), password=None)
        return key.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode()
    with tempfile.NamedTemporaryFile('w', prefix='catena-key-', delete=False) as f:
        f.write(private)
        path = f.name
    try:
        out = subprocess.run(['ssh-keygen', '-y', '-f', path], capture_output=True,
                             text=True, timeout=30)
        return out.stdout.strip()
    finally:
        os.unlink(path)


def make_user_key(owner: str, cluster: str) -> str:
    """Make (or replace) `owner`'s key for `cluster`; returns the public key line."""
    from ..identity import Principal, vault
    v = vault()
    if v is None:
        raise FileAccessError('this server has no credential vault')
    pair = new_key(f"catena:{owner}@{cluster}")
    v.set_token(Principal(owner), _vault_name(cluster), pair['private'])
    return pair['public']


def delete_user_key(owner: str, cluster: str) -> bool:
    from ..identity import Principal, vault
    v = vault()
    return bool(v and v.delete_token(Principal(owner), _vault_name(cluster)))
