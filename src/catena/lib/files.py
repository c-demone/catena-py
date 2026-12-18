# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Reading files that live on the cluster (job logs, driver events).

slurmrestd doesn't serve files, so catena reads them the way you would:
directly when it shares the cluster's filesystem, or over ssh for a remote
profile with `ssh_files` (or `ssh_tunnel`) set. Read-only, never writes.
"""
from __future__ import annotations

import shlex
import subprocess
import time
from pathlib import Path
from typing import Iterator, List, Optional


class FileAccessError(RuntimeError):
    """A file on the cluster can't be read from here."""


class Files:
    where = 'here'

    def read(self, path: str) -> Optional[str]:
        """The file's text, or None if it doesn't exist."""
        raise NotImplementedError

    def list(self, folder: str, suffix: str = '') -> List[str]:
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


class SshFiles(Files):

    def __init__(self, target: str):
        self.target = target
        self.where = f'ssh {target}'

    def _run(self, command: str) -> subprocess.CompletedProcess:
        cmd = ['ssh', '-o', 'BatchMode=yes'] + shlex.split(self.target) + [command]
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

    def list(self, folder: str, suffix: str = '') -> List[str]:
        self._refuse(folder)


def files_for(profile_name: str, profile, remote: bool) -> Files:
    """How to read cluster files for a run made with this profile."""
    if not remote:
        return LocalFiles()
    target = getattr(profile, 'ssh_files', None) or getattr(profile, 'ssh_tunnel', None)
    return SshFiles(target) if target else NoFiles(profile_name)
