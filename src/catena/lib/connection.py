# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
How catena reaches a cluster's slurmrestd: the base URL, TLS verification
and an optional SSH tunnel. One Endpoint per cluster profile, shared by every
job and client.

Profile keys:

  api_proto / api_host / api_port   where slurmrestd listens
  tls_verify      true (default), false, or a path to a CA bundle (PEM) for
                  sites whose certificate isn't signed by a public CA
  ssh_tunnel      'user@login-node' (anything `ssh` accepts, including a Host
                  from ~/.ssh/config). catena runs
                    ssh -N -L 127.0.0.1:<free port>:<api_host>:<api_port> <ssh_tunnel>
                  and talks to the local end; api_host is then resolved by the
                  login node. Needs key or agent authentication (no prompts).
                  The tunnel encrypts the traffic, so use api_proto: http with it.
"""
from __future__ import annotations

import atexit
import os
import shlex
import socket
import subprocess
import time
from pathlib import Path
from typing import Dict, Optional, Union

from loguru import logger


class ClusterConnectionError(RuntimeError):
    """The cluster's slurmrestd can't be reached as configured."""


class Endpoint:

    def __init__(self, profile_name: str, profile):
        self.profile_name = profile_name
        self.proto = getattr(profile, 'api_proto', None) or 'http'
        self.host = profile.api_host
        self.port = int(getattr(profile, 'api_port', None) or 6820)
        self.tunnel_target: Optional[str] = getattr(profile, 'ssh_tunnel', None)
        verify = getattr(profile, 'tls_verify', True)
        self.verify: Union[bool, str] = _verify_value(verify)
        self._tunnel: Optional[subprocess.Popen] = None
        self._local_port: Optional[int] = None

    # ---------- addresses ----------

    def root(self) -> str:
        """scheme://host:port, through the tunnel if there is one."""
        if self.tunnel_target:
            self._ensure_tunnel()
            # the tunnel already encrypts; with https a certificate issued for
            # api_host won't match 127.0.0.1, so tunnels normally use http
            return f"{self.proto}://127.0.0.1:{self._local_port}"
        return f"{self.proto}://{self.host}:{self.port}"

    def base(self, api_version: str) -> str:
        return f"{self.root()}/slurm/v{api_version}"

    def describe(self) -> str:
        where = f"{self.proto}://{self.host}:{self.port}"
        if self.tunnel_target:
            where += f" via ssh {self.tunnel_target}"
        if self.proto == 'https' and self.verify is False:
            where += " (certificate not verified)"
        elif isinstance(self.verify, str):
            where += f" (CA {self.verify})"
        return where

    def request_kwargs(self) -> Dict[str, object]:
        """Extra arguments for requests.get/post/delete."""
        return {'verify': self.verify, 'timeout': 30}

    # ---------- ssh tunnel ----------

    def _ensure_tunnel(self) -> None:
        if self._tunnel is not None and self._tunnel.poll() is None:
            return
        self._local_port = _free_port()
        cmd = ['ssh', '-N',
               '-o', 'BatchMode=yes',
               '-o', 'ExitOnForwardFailure=yes',
               '-o', 'ServerAliveInterval=30',
               '-L', f'127.0.0.1:{self._local_port}:{self.host}:{self.port}']
        cmd += shlex.split(self.tunnel_target)
        logger.debug(f"opening ssh tunnel: {' '.join(cmd)}")
        try:
            self._tunnel = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.PIPE, text=True)
        except FileNotFoundError:
            raise ClusterConnectionError(
                "ssh_tunnel is set but no `ssh` command was found "
                "(OpenSSH comes with macOS, Linux and Windows 10+)") from None
        atexit.register(self.close)

        deadline = time.time() + 20
        while time.time() < deadline:
            if self._tunnel.poll() is not None:
                err = (self._tunnel.stderr.read() or '').strip()
                self._tunnel = None
                raise ClusterConnectionError(
                    f"ssh tunnel to {self.tunnel_target} failed: {err or 'ssh exited'}. "
                    f"Check that `ssh {self.tunnel_target}` works without a password "
                    f"prompt (use a key or ssh-agent).")
            try:
                with socket.create_connection(('127.0.0.1', self._local_port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.2)
        self.close()
        raise ClusterConnectionError(f"ssh tunnel to {self.tunnel_target} didn't open within 20s")

    def close(self) -> None:
        if self._tunnel is not None and self._tunnel.poll() is None:
            self._tunnel.terminate()
            try:
                self._tunnel.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._tunnel.kill()
        self._tunnel = None


def _verify_value(value) -> Union[bool, str]:
    if value is None or value is True:
        return True
    if value is False:
        return False
    text = str(value).strip()
    if text.lower() in ('true', 'yes', '1'):
        return True
    if text.lower() in ('false', 'no', '0'):
        return False
    path = Path(os.path.expandvars(text)).expanduser()
    if not path.is_file():
        raise ClusterConnectionError(f"tls_verify: CA bundle not found: {path}")
    return str(path)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


_shared: Dict[tuple, Endpoint] = {}


def endpoint_for(profile_name: str, profile) -> Endpoint:
    key = (profile_name, profile.api_host, str(getattr(profile, 'api_port', '')),
           getattr(profile, 'api_proto', None), getattr(profile, 'ssh_tunnel', None),
           str(getattr(profile, 'tls_verify', True)))
    if key not in _shared:
        _shared[key] = Endpoint(profile_name, profile)
    return _shared[key]


def reset() -> None:
    for ep in _shared.values():
        ep.close()
    _shared.clear()
