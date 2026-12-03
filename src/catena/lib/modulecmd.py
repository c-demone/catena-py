# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Python bridge to Environment Modules / Lmod.

Off-cluster (no module system) this degrades to a no-op with a warning
instead of crashing on import.
"""
import os
import re
import subprocess

_moduleshome = os.environ.get('MODULESHOME')
if os.environ.get('MODULEPATH') is None and _moduleshome:
    _spec = os.path.join(_moduleshome, 'init', '.modulespath')
    if os.path.isfile(_spec):
        with open(_spec) as f:
            paths = [re.sub("#.*$", '', line).strip() for line in f]
        os.environ['MODULEPATH'] = ':'.join(p for p in paths if p)

if os.environ.get('LOADEDMODULES') is None:
    os.environ['LOADEDMODULES'] = ''


_warned = []


def module(*args):
    if isinstance(args[0], list):
        args = args[0]
    else:
        args = list(args)

    # Lmod takes precedence over Environment Modules when both exist
    modcmd = os.environ.get('LMOD_CMD') or os.environ.get('MODULES_CMD')
    if not modcmd:
        if not _warned:
            from loguru import logger
            logger.debug("no module system found (LMOD_CMD/MODULES_CMD unset); "
                         "'module' calls are skipped")
            _warned.append(True)
        return

    output, _ = subprocess.Popen([modcmd, 'python'] + args,
                                 stdout=subprocess.PIPE).communicate()
    exec(output)
