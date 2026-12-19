# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Lux backends: how a cluster keeps the data its jobs hand each other.

Both backends share one contract (catena.lib.lux): the same manifests, the same
LUX_* variables, the same folder layout and `_lux.json` files, so a pipeline moves
between them unchanged. A cluster profile picks one:

    clusters:
      hpc:
        lux_backend: local     # default
        ...

* **local** (Lux Local, built in): plain folders on a filesystem the jobs share. No
  daemon; outputs are sealed by `python3 -m lux seal` (or a `lux` command on PATH).
* **fabric** (Lux Fabric, the Rust Lux): multi-site, cloud bursting, the HSM-like
  mount. Outputs are sealed by `luxdf seal`, which also registers them with the
  fabric's catalog. Not in this release: a profile that asks for it is refused with
  a clear message (planned for catena 0.9, with the Rust Lux's `luxdf`).
"""
from __future__ import annotations

from typing import Dict, Type

NAMES = ('local', 'fabric')


class LuxBackend:
    """What catena needs from a Lux backend: a name, a check, and how jobs seal outputs."""
    name = ''
    title = ''

    def check(self) -> None:
        """Raise RuntimeError with a message for the person if this backend can't be used."""

    def seal_shell(self) -> str:
        """The body of the driver's bash `lux_seal` function; "$1" is the output's folder."""
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<LuxBackend {self.name}>"


class LocalBackend(LuxBackend):
    name = 'local'
    title = 'Lux Local'

    def seal_shell(self) -> str:
        return 'if command -v lux >/dev/null 2>&1; then lux seal "$1"; else python3 -m lux seal "$1"; fi'


class FabricBackend(LuxBackend):
    name = 'fabric'
    title = 'Lux Fabric'

    def check(self) -> None:
        raise RuntimeError(
            "this cluster profile asks for lux_backend: fabric, but Lux Fabric isn't "
            "supported by this catena yet; use lux_backend: local (the default)")

    def seal_shell(self) -> str:
        return ('if ! command -v luxdf >/dev/null 2>&1; then '
                'echo "catena: luxdf (Lux Fabric) is not on PATH on this node" >&2; return 1; fi\n'
                '    luxdf seal "$1"')


BACKENDS: Dict[str, Type[LuxBackend]] = {'local': LocalBackend, 'fabric': FabricBackend}


def backend_for(name: str | None) -> LuxBackend:
    """The backend a profile names; None or empty is Lux Local."""
    key = (name or 'local').strip().lower()
    if key not in BACKENDS:
        raise ValueError(f"lux_backend must be one of {', '.join(NAMES)}, not '{name}'")
    return BACKENDS[key]()
